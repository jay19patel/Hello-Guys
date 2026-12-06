"""Staff-only AI Control Center views for LLM Models, Knowledge Bases, Agent Memory, and Triggers."""

from collections.abc import Callable
from functools import wraps

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.safety import int_or
from hello_guy_ai.assistants import AIAssistant
from hello_guy_ai.models import AgentMemory, Document, KnowledgeBase, LLMModel, Run, Thread, Trigger


def _staff_view(fn: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Require an authenticated staff or superuser account."""

    @login_required
    @wraps(fn)
    def wrapper(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        if not (request.user.is_staff or request.user.is_superuser):
            return render(request, "403.html", status=403)
        return fn(request, *args, **kwargs)

    return wrapper


def _superuser_view(fn: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Require an authenticated superuser (Admin) account."""

    @login_required
    @wraps(fn)
    def wrapper(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        if not request.user.is_superuser:
            return render(request, "403.html", status=403)
        return fn(request, *args, **kwargs)

    return wrapper


def _validation_error_text(exc: ValidationError) -> str:
    if hasattr(exc, "message_dict"):
        return "; ".join(f"{field}: {', '.join(errs)}" for field, errs in exc.message_dict.items())
    return "; ".join(exc.messages)


def _reindex_if_embedding_changed(request: HttpRequest, before: str) -> None:
    from hello_guy_ai.services.rag import embedding_config

    after = embedding_config()[0]
    if after == before:
        return
    from hello_guy_ai.tasks.actors import reindex_knowledge

    transaction.on_commit(reindex_knowledge.send)
    messages.warning(
        request,
        f"Embedding model changed ({before} -> {after}): every knowledge document is being re-indexed.",
    )


@_superuser_view
def ai_models(request: HttpRequest) -> HttpResponse:
    """List, add, activate, and delete Chat & Embedding LLMModel configurations."""
    from hello_guy_ai.services.rag import embedding_config

    if request.method == "POST":
        action = request.POST.get("action", "")
        before_embed = embedding_config()[0]
        if action == "create":
            model = LLMModel(
                name=(request.POST.get("name") or "").strip(),
                kind=request.POST.get("kind") or LLMModel.Kind.CHAT,
                model_id=(request.POST.get("model_id") or "").strip(),
                api_base=(request.POST.get("api_base") or "").strip(),
                enabled=bool(request.POST.get("enabled")),
                is_default=bool(request.POST.get("is_default")),
            )
            raw_min = (request.POST.get("min_score") or "").strip()
            if raw_min:
                try:
                    model.min_score = float(raw_min)
                except ValueError:
                    messages.error(request, "Min similarity must be a number between 0 and 1.")
                    return redirect("hello_guy_ai_models")
            raw_key = (request.POST.get("api_key") or "").strip()
            if raw_key:
                model.set_api_key(raw_key)
            try:
                model.full_clean()
                model.save()
                _reindex_if_embedding_changed(request, before_embed)
                messages.success(request, f"Saved LLM model '{model.name}'.")
            except ValidationError as exc:
                messages.error(request, _validation_error_text(exc))
            return redirect("hello_guy_ai_models")

        obj = get_object_or_404(LLMModel, pk=int_or(request.POST.get("id"), 0))
        if action == "set-default":
            obj.is_default = True
            obj.enabled = True
            obj.save()
            _reindex_if_embedding_changed(request, before_embed)
            messages.success(request, f"'{obj.name}' is now the default {obj.get_kind_display()} model.")
        elif action == "toggle-enabled":
            obj.enabled = not obj.enabled
            obj.save(update_fields=["enabled"])
            _reindex_if_embedding_changed(request, before_embed)
            messages.success(request, f"'{obj.name}' {'enabled' if obj.enabled else 'disabled'}.")
        elif action == "delete":
            name = obj.name
            obj.delete()
            _reindex_if_embedding_changed(request, before_embed)
            messages.success(request, f"Deleted LLM model '{name}'.")
        return redirect("hello_guy_ai_models")

    models_qs = list(LLMModel.objects.order_by("kind", "-is_default", "name"))
    return render(request, "hello_guy_ai/models.html", {
        "models": models_qs,
        "chat_models": [m for m in models_qs if m.kind == LLMModel.Kind.CHAT],
        "embed_models": [m for m in models_qs if m.kind == LLMModel.Kind.EMBEDDING],
        "active_chat": LLMModel.default(LLMModel.Kind.CHAT),
        "active_embed": LLMModel.default(LLMModel.Kind.EMBEDDING),
    })


@_staff_view
def ai_knowledge(request: HttpRequest) -> HttpResponse:
    """Manage RAG Knowledge Bases and Documents (upload, re-index, delete)."""
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action in ("create-kb", "toggle-kb", "delete-doc") and not request.user.is_superuser:
            return render(request, "403.html", status=403)
        if action == "create-kb":
            kb = KnowledgeBase(
                slug=(request.POST.get("slug") or "").strip(),
                name=(request.POST.get("name") or "").strip(),
                description=(request.POST.get("description") or "").strip(),
                enabled=bool(request.POST.get("enabled")),
            )
            try:
                kb.full_clean()
                kb.save()
                messages.success(request, f"Created knowledge base '{kb.name}'.")
            except ValidationError as exc:
                messages.error(request, _validation_error_text(exc))
            return redirect("hello_guy_ai_knowledge")

        if action == "toggle-kb":
            kb = get_object_or_404(KnowledgeBase, pk=int_or(request.POST.get("id"), 0))
            kb.enabled = not kb.enabled
            kb.save(update_fields=["enabled"])
            messages.success(request, f"Knowledge base '{kb.name}' {'enabled' if kb.enabled else 'paused'}.")
            return redirect("hello_guy_ai_knowledge")

        if action == "upload-doc":
            kb = get_object_or_404(KnowledgeBase, pk=int_or(request.POST.get("knowledge_base"), 0))
            uploaded = request.FILES.get("file")
            title = (request.POST.get("title") or (uploaded.name if uploaded else "")).strip()
            doc = Document(
                knowledge_base=kb,
                title=title[:255],
                file=uploaded,
                uploaded_by=request.user,
            )
            try:
                doc.full_clean()
                doc.save()
                from hello_guy_ai.tasks.actors import ingest_document

                ingest_document.send(doc.pk)
                messages.success(request, f"Uploaded '{doc.title}' and queued for indexing.")
            except ValidationError as exc:
                messages.error(request, _validation_error_text(exc))
            except Exception as exc:
                messages.warning(request, f"Uploaded '{doc.title}', but indexing queue failed: {exc}")
            return redirect("hello_guy_ai_knowledge")

        doc = get_object_or_404(Document, pk=int_or(request.POST.get("id"), 0))
        if action == "reindex-doc":
            doc.status = Document.Status.PENDING
            doc.error = ""
            doc.save(update_fields=["status", "error"])
            try:
                from hello_guy_ai.tasks.actors import ingest_document

                ingest_document.send(doc.pk)
                messages.success(request, f"Re-indexing queued for '{doc.title}'.")
            except Exception as exc:
                messages.error(request, f"Could not enqueue re-index: {exc}")
        elif action == "delete-doc":
            title = doc.title
            doc.delete()
            messages.success(request, f"Deleted document '{title}'.")
        return redirect("hello_guy_ai_knowledge")

    kbs = KnowledgeBase.objects.annotate(
        doc_count=Count("documents"),
        ready_count=Count("documents", filter=Q(documents__status=Document.Status.READY)),
        failed_count=Count("documents", filter=Q(documents__status=Document.Status.FAILED)),
        total_chunks=Sum("documents__chunk_count"),
    ).order_by("name")

    q = (request.GET.get("q") or "").strip()
    kb_filter = (request.GET.get("kb") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()

    docs_qs = Document.objects.select_related("knowledge_base", "uploaded_by").order_by("-updated_at")
    if q:
        docs_qs = docs_qs.filter(Q(title__icontains=q) | Q(knowledge_base__name__icontains=q))
    if kb_filter:
        docs_qs = docs_qs.filter(knowledge_base__slug=kb_filter)
    if status_filter:
        docs_qs = docs_qs.filter(status=status_filter)

    page_obj = Paginator(docs_qs, 25).get_page(request.GET.get("page"))
    return render(request, "hello_guy_ai/knowledge.html", {
        "knowledge_bases": kbs,
        "documents": page_obj,
        "page_obj": page_obj,
        "q": q,
        "kb_filter": kb_filter,
        "status_filter": status_filter,
        "doc_statuses": Document.Status.choices,
        "embed_model": LLMModel.default(LLMModel.Kind.EMBEDDING),
    })


@_staff_view
def ai_memory(request: HttpRequest) -> HttpResponse:
    """View, create, toggle, and delete durable AgentMemory facts."""
    if request.method == "POST":
        if not request.user.is_superuser:
            return render(request, "403.html", status=403)
        action = request.POST.get("action", "")
        if action == "create":
            scope = request.POST.get("scope") or AgentMemory.Scope.AGENT
            content = (request.POST.get("content") or "").strip()
            if not content:
                messages.error(request, "Memory content is required.")
                return redirect("hello_guy_ai_memory")
            AgentMemory.objects.create(
                agent_key=(request.POST.get("agent_key") or "").strip(),
                scope=scope,
                user=request.user if scope == AgentMemory.Scope.USER else None,
                content=content,
                keywords=(request.POST.get("keywords") or "").strip()[:500],
                origin=AgentMemory.Origin.AGENT,
                is_active=True,
            )
            messages.success(request, "Added agent memory.")
            return redirect("hello_guy_ai_memory")

        mem = get_object_or_404(AgentMemory, pk=int_or(request.POST.get("id"), 0))
        if action == "toggle":
            mem.is_active = not mem.is_active
            mem.save(update_fields=["is_active"])
            messages.success(request, f"Memory {'activated' if mem.is_active else 'paused'}.")
        elif action == "delete":
            mem.delete()
            messages.success(request, "Deleted memory.")
        return redirect("hello_guy_ai_memory")

    agent_filter = (request.GET.get("agent") or "").strip()
    origin_filter = (request.GET.get("origin") or "").strip()
    q = (request.GET.get("q") or "").strip()
    qs = AgentMemory.objects.select_related("user").order_by("-created_at")
    if agent_filter:
        qs = qs.filter(agent_key=agent_filter)
    if origin_filter:
        qs = qs.filter(origin=origin_filter)
    if q:
        qs = qs.filter(Q(content__icontains=q) | Q(keywords__icontains=q))
    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))
    agents = [{"id": cls.id, "name": cls.name} for cls in AIAssistant.registry().values()]
    return render(request, "hello_guy_ai/memory.html", {
        "memories": page_obj,
        "page_obj": page_obj,
        "agents": agents,
        "agent_filter": agent_filter,
        "origin_filter": origin_filter,
        "q": q,
    })


@_staff_view
def ai_triggers(request: HttpRequest) -> HttpResponse:
    """Manage event-driven and scheduled cron Triggers."""
    if request.method == "POST":
        if not request.user.is_superuser:
            return render(request, "403.html", status=403)
        action = request.POST.get("action", "")
        if action in ("create", "update"):
            trig = get_object_or_404(Trigger, pk=int_or(request.POST.get("id"), 0)) if action == "update" else Trigger()
            ct_id = int_or(request.POST.get("content_type"), 0)
            trig.name = (request.POST.get("name") or "").strip()
            trig.agent_id = (request.POST.get("agent_id") or "").strip()
            trig.event = request.POST.get("event") or Trigger.Event.SCHEDULED
            trig.content_type = ContentType.objects.filter(pk=ct_id).first() if ct_id else None
            trig.condition = (request.POST.get("condition") or "").strip()
            trig.prompt_template = (request.POST.get("prompt_template") or "").strip()
            trig.cron = (request.POST.get("cron") or "").strip()
            trig.run_as_id = int_or(request.POST.get("run_as"), 0) or request.user.pk
            trig.auto_approve = bool(request.POST.get("auto_approve"))
            trig.enabled = bool(request.POST.get("enabled"))
            try:
                trig.full_clean()
                trig.save()
                messages.success(request, f"{'Saved' if action == 'update' else 'Created'} trigger '{trig.name}'.")
            except ValidationError as exc:
                messages.error(request, _validation_error_text(exc))
                if action == "update":
                    return redirect(f"{reverse('hello_guy_ai_triggers')}?edit={trig.pk}")
            return redirect("hello_guy_ai_triggers")

        trig = get_object_or_404(Trigger, pk=int_or(request.POST.get("id"), 0))
        if action == "toggle":
            trig.enabled = not trig.enabled
            trig.save(update_fields=["enabled"])
            messages.success(request, f"Trigger '{trig.name}' {'enabled' if trig.enabled else 'paused'}.")
        elif action == "fire":
            try:
                from hello_guy_ai.tasks.actors import fire_trigger

                fire_trigger.send(trig.pk)
                messages.success(request, f"Queued trigger '{trig.name}' to run now.")
            except Exception as exc:
                messages.error(request, f"Could not enqueue trigger: {exc}")
        elif action == "delete":
            name = trig.name
            trig.delete()
            messages.success(request, f"Deleted trigger '{name}'.")
        return redirect("hello_guy_ai_triggers")

    q = (request.GET.get("q") or "").strip()
    event_filter = (request.GET.get("event") or "").strip()
    triggers_qs = Trigger.objects.select_related("content_type", "run_as").order_by("-enabled", "name")
    if q:
        triggers_qs = triggers_qs.filter(Q(name__icontains=q) | Q(agent_id__icontains=q) | Q(prompt_template__icontains=q))
    if event_filter:
        triggers_qs = triggers_qs.filter(event=event_filter)
    page_obj = Paginator(triggers_qs, 25).get_page(request.GET.get("page"))
    agents = [{"id": cls.id, "name": cls.name} for cls in AIAssistant.registry().values()]
    content_types = ContentType.objects.filter(app_label__in=["cms", "crm", "pms", "core", "meta_connector"]).order_by("app_label", "model")
    staff_users = get_user_model().objects.filter(is_active=True, is_staff=True).order_by("username")
    return render(request, "hello_guy_ai/triggers.html", {
        "triggers": page_obj,
        "page_obj": page_obj,
        "q": q,
        "event_filter": event_filter,
        "agents": agents,
        "content_types": content_types,
        "staff_users": staff_users,
        "events": Trigger.Event.choices,
        "editing": Trigger.objects.filter(pk=int_or(request.GET.get("edit"), 0)).first(),
    })


@_staff_view
def ai_threads(request: HttpRequest) -> HttpResponse:
    """Inspect all AI chat threads (internal, website, Meta, trigger) with filters and delete."""
    if request.method == "POST" and request.POST.get("action") == "delete":
        if not request.user.is_superuser:
            return render(request, "403.html", status=403)
        thread = get_object_or_404(Thread, pk=request.POST.get("id"))
        if thread.runs.filter(status__in=Run.ACTIVE).exists():
            messages.error(request, "Cannot delete a thread while a run is active or paused.")
        else:
            name = thread.name or str(thread.pk)
            thread.delete()
            messages.success(request, f"Deleted thread '{name}'.")
        return redirect("hello_guy_ai_threads")

    assistant_filter = (request.GET.get("assistant") or "").strip()
    source_filter = (request.GET.get("source") or "").strip()
    state_filter = (request.GET.get("state") or "").strip()
    q = (request.GET.get("q") or "").strip()

    qs = Thread.objects.select_related("created_by", "handled_by").annotate(
        msg_count=Count("messages", distinct=True),
        run_count=Count("runs", distinct=True),
    ).order_by("-updated_at")
    if assistant_filter:
        qs = qs.filter(assistant_id=assistant_filter)
    if source_filter:
        qs = qs.filter(source=source_filter)
    if state_filter == "waiting":
        qs = qs.filter(needs_human=True)
    elif state_filter == "live":
        qs = qs.filter(human_mode=True)
    elif state_filter == "ai":
        qs = qs.filter(needs_human=False, human_mode=False)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(external_id__icontains=q) | Q(created_by__username__icontains=q))

    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))
    agents = [{"id": cls.id, "name": cls.name} for cls in AIAssistant.registry().values()]
    return render(request, "hello_guy_ai/threads.html", {
        "threads": page_obj,
        "page_obj": page_obj,
        "agents": agents,
        "assistant_filter": assistant_filter,
        "source_filter": source_filter,
        "state_filter": state_filter,
        "q": q,
        "stats": {
            "total": Thread.objects.count(),
            "waiting": Thread.objects.filter(needs_human=True).count(),
            "live": Thread.objects.filter(human_mode=True).count(),
            "external": Thread.objects.exclude(external_id="").count(),
        },
    })


@_staff_view
def ai_thread_detail(request: HttpRequest, thread_id) -> HttpResponse:
    """Read-only inspection of one AI thread's messages and runs."""
    thread = get_object_or_404(Thread.objects.select_related("created_by", "handled_by"), pk=thread_id)
    msgs_qs = thread.messages.select_related("run").order_by("id")
    runs_qs = thread.runs.order_by("-created_at")
    msgs_page = Paginator(msgs_qs, 50).get_page(request.GET.get("page"))
    runs_page = Paginator(runs_qs, 25).get_page(request.GET.get("runs_page"))
    return render(request, "hello_guy_ai/thread_detail.html", {
        "thread": thread,
        "msgs": msgs_page,
        "page_obj": msgs_page,
        "runs": runs_page,
        "runs_page_obj": runs_page,
    })


# Ready-made recurring jobs, so an assistant can work like a team member without hand-writing a trigger.
SUGGESTED_JOBS = [
    {
        "key": "followup_sweep", "agent_id": "sales_assistant", "name": "Daily follow-up sweep", "cron": "0 10 * * 1-5",
        "summary": "Every weekday at 10 AM: finds silent customers and stale deals and books the next follow-up.",
        "prompt": (
            "Daily follow-up sweep ({{ now|date:'D d M' }}). Call customers_needing_attention. For each customer "
            "(max 8), read get_talking_points, then create ONE follow-up for today or tomorrow with a short suggested "
            "message in the note (try a different channel if they ignored the last ones). Skip customers that already "
            "have a pending follow-up. Finish with save_brief summarising who needs what."
        ),
    },
    {
        "key": "project_watch", "agent_id": "ops_analyst", "name": "Project watch", "cron": "30 9 * * 1-5",
        "summary": "Every weekday at 9:30 AM: checks project health and flags late or blocked work.",
        "prompt": (
            "Project watch ({{ now|date:'D d M' }}). Call project_health. For every at-risk or delayed project, "
            "list the late tasks and who owns them, and send_global_notification to the team with the 3 most urgent. "
            "Save a short brief with save_brief."
        ),
    },
]


@_staff_view
def ai_agents(request: HttpRequest) -> HttpResponse:
    """The AI team: each assistant as an employee card (role, tools, recurring jobs, recent work)."""
    from datetime import timedelta

    from django.db.models.functions import TruncDate
    from django.utils import timezone

    from core.models import FollowUp
    from crm.models import CustomerFact
    from hello_guy_ai.services.agents import list_agents

    if request.method == "POST":
        if not request.user.is_superuser:
            return render(request, "403.html", status=403)
        job = next((j for j in SUGGESTED_JOBS if j["key"] == request.POST.get("job")), None)
        if job is None or not AIAssistant.registry().get(job["agent_id"]):
            messages.error(request, "Unknown job.")
        elif Trigger.objects.filter(agent_id=job["agent_id"], name=job["name"]).exists():
            messages.info(request, f"'{job['name']}' is already set up.")
        else:
            Trigger.objects.create(name=job["name"], agent_id=job["agent_id"], event=Trigger.Event.SCHEDULED,
                                   cron=job["cron"], prompt_template=job["prompt"], run_as=request.user)
            messages.success(request, f"'{job['name']}' added. Pause or edit it under Triggers.")
        return redirect("hello_guy_ai_agents")

    since = timezone.now() - timedelta(days=7)
    runs = Run.objects.filter(created_at__gte=since)
    stats = {
        row["thread__assistant_id"]: row
        for row in runs.values("thread__assistant_id").annotate(
            total=Count("id"), ok=Count("id", filter=Q(status=Run.Status.SUCCEEDED)),
            failed=Count("id", filter=Q(status=Run.Status.FAILED)), cost=Sum("cost_usd"))
    }
    jobs_by_agent: dict[str, list] = {}
    for trig in Trigger.objects.order_by("-enabled", "name"):
        jobs_by_agent.setdefault(trig.agent_id, []).append(trig)
    agents = list_agents(request.user)
    for agent in agents:
        agent["stats"] = stats.get(agent["id"], {})
        agent["jobs"] = jobs_by_agent.get(agent["id"], [])
        agent["suggested"] = [j for j in SUGGESTED_JOBS if j["agent_id"] == agent["id"]
                              and not any(t.name == j["name"] for t in agent["jobs"])]

    day0 = timezone.localdate() - timedelta(days=13)
    per_day = {(r["day"], r["status"]): r["n"] for r in Run.objects.filter(created_at__date__gte=day0)
               .annotate(day=TruncDate("created_at")).values("day", "status").annotate(n=Count("id"))}
    days = [day0 + timedelta(days=i) for i in range(14)]
    return render(request, "hello_guy_ai/agents.html", {
        "agents": agents,
        "totals": {
            "runs": runs.count(),
            "failed": runs.filter(status=Run.Status.FAILED).count(),
            "todos": FollowUp.objects.filter(source=FollowUp.Source.AI, created_at__gte=since).count(),
            "facts": CustomerFact.objects.filter(added_by_ai=True, created_at__gte=since).count(),
        },
        "runs_chart": {"type": "bar", "stacked": True, "labels": [d.strftime("%d %b") for d in days], "datasets": [
            {"label": "Succeeded", "data": [per_day.get((d, Run.Status.SUCCEEDED), 0) for d in days], "color": "ok"},
            {"label": "Failed", "data": [per_day.get((d, Run.Status.FAILED), 0) for d in days], "color": "bad"},
        ]},
    })


@_superuser_view
def ai_settings_page(request: HttpRequest) -> HttpResponse:
    """AI → Settings: models in use, language voices, speech-to-text, calling (LiveKit) and every agent's voice/model."""
    from core.audit import log_event
    from hello_guy_ai.models import AgentProfile, AIConfig
    from hello_guy_ai.services.voice import VOICE_CHOICES

    cfg = AIConfig.get_solo()
    voices = {v for v, _ in VOICE_CHOICES}
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "research":
            topics = [t.strip()[:100] for t in (request.POST.get("research_topics") or "").splitlines() if t.strip()]
            cfg.research_topics = "\n".join(topics[:10])
            if request.POST.get("clear_youtube_api_key"):
                cfg.set_secret("youtube_api_key", "")
            elif key := (request.POST.get("youtube_api_key") or "").strip():
                cfg.set_secret("youtube_api_key", key)
            cfg.save()
            log_event(request, app="ai", action="settings.research", target_label="AI settings", target_url="/ai/settings/")
            messages.success(request, "Research settings saved.")
        elif action in ("voices", "stt", "calling"):
            fields = {"voices": ("tts_voice_en", "tts_voice_hi", "tts_voice_gu"), "stt": ("stt_base_url", "stt_model"),
                      "calling": ("livekit_url", "livekit_public_url", "livekit_api_key")}[action]
            for name in fields:
                value = (request.POST.get(name) or "").strip()
                if name.startswith("tts_voice") and value and value not in voices:
                    messages.error(request, f"Unknown voice: {value}")
                    return redirect("hello_guy_ai_settings")
                setattr(cfg, name, value[:255])
            for secret in {"stt": ("stt_api_key",), "calling": ("livekit_api_secret",)}.get(action, ()):
                if request.POST.get(f"clear_{secret}"):
                    cfg.set_secret(secret, "")
                elif value := (request.POST.get(secret) or "").strip():  # blank = keep the saved one
                    cfg.set_secret(secret, value)
            cfg.save()
            log_event(request, app="ai", action=f"settings.{action}", target_label="AI settings", target_url="/ai/settings/")
            note = " Restart the voice agent (livekit-agent) to use it in calls." if action in ("stt", "calling") else ""
            messages.success(request, "Saved." + note)
        elif action == "agent":
            agent_id = (request.POST.get("agent_id") or "").strip()
            if agent_id not in AIAssistant.registry():
                messages.error(request, "Unknown assistant.")
                return redirect("hello_guy_ai_settings")
            voice = (request.POST.get("voice") or "").strip()
            accent = (request.POST.get("accent") or "").strip()
            profile, _ = AgentProfile.objects.get_or_create(agent_id=agent_id)
            profile.role = (request.POST.get("role") or "").strip()[:100]
            profile.voice = voice if voice in voices else ""
            profile.accent = accent if len(accent) == 7 and accent.startswith("#") else ""
            profile.llm = LLMModel.objects.filter(pk=int_or(request.POST.get("llm"), 0), kind=LLMModel.Kind.CHAT).first()
            profile.in_meeting = bool(request.POST.get("in_meeting"))
            profile.save()
            log_event(request, app="ai", action="settings.agent", target_label=agent_id, target_url="/ai/settings/")
            messages.success(request, f"Saved {AIAssistant.registry()[agent_id].name}.")
        return redirect(f"{reverse('hello_guy_ai_settings')}#{action}")

    profiles = {p.agent_id: p for p in AgentProfile.objects.select_related("llm")}
    agents = [{"id": cls.id, "name": cls.name, "description": cls.description, "code_llm": cls.llm or "",
               "profile": profiles.get(cls.id) or AgentProfile(agent_id=cls.id)}
              for cls in sorted(AIAssistant.registry().values(), key=lambda c: c.name)]
    stt, livekit = cfg.effective_stt(), cfg.effective_livekit()
    return render(request, "hello_guy_ai/settings.html", {
        "cfg": cfg,
        "voice_choices": VOICE_CHOICES,
        "effective_voices": {lang: cfg.voice_for(lang) for lang in ("en", "hi", "gu")},
        "stt": {**stt, "api_key": bool(stt["api_key"])},
        "livekit": {**livekit, "api_secret": bool(livekit["api_secret"])},
        "youtube_key_from_env": not cfg.youtube_api_key_encrypted and bool(cfg.youtube_api_key()),
        "agents": agents,
        "chat_models": LLMModel.objects.filter(kind=LLMModel.Kind.CHAT, enabled=True).order_by("name"),
        "defaults": {kind: LLMModel.default(kind) for kind in LLMModel.Kind.values},
    })


@_staff_view
def ai_voice_sample(request: HttpRequest) -> HttpResponse:
    """A short MP3 so the settings page can play a voice before you pick it."""
    from hello_guy_ai.exceptions import VoiceProcessingError
    from hello_guy_ai.services.voice import VOICE_CHOICES, synthesize_speech

    voice = request.GET.get("voice", "")
    if voice not in {v for v, _ in VOICE_CHOICES}:
        return HttpResponse("Unknown voice", status=400)
    sample = "નમસ્તે, હું તમારી મદદ કરીશ." if voice.startswith("gu") else "नमस्ते, मैं आपकी मदद करूँगी।" if voice.startswith("hi") \
        else "Hello! This is how I will sound on your calls and videos."
    try:
        return HttpResponse(synthesize_speech(sample, voice=voice), content_type="audio/mpeg")
    except VoiceProcessingError as exc:
        return HttpResponse(str(exc), status=502)
