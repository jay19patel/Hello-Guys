"""Creative Studio (/creative-studio/): brief → AI script (editable) → render → preview / download."""

import io
import mimetypes
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from django.contrib import messages
from django.core.files.base import ContentFile
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, ListView, TemplateView

from core.audit import log_event
from core.roles import ADMIN, AGENT, VIEWER, RoleRequiredMixin, has_role
from core.safety import ActionsMixin, int_or
from hello_guy_ai.services.voice import VOICE_CHOICES
from creative_studio.media import check_image, check_music, image_slots, images_by_slot, voice_sample
from creative_studio.models import AssetImage, ContentIdea, CreativeAsset, MusicTrack, StudioSkill, StudioVoice
from creative_studio.explainer import MOODS, VISUALS
from creative_studio.script import PACK_STATE, VIDEO_STATE, builtin_skill, clean_script, normalized
from creative_studio.tasks import approve_idea, queue_again, queue_render, queue_script, request_rework, research_task

EXTRA_ROWS = 2  # empty scene/section rows offered when editing a script
PRODUCT_SCENE_TYPES = [("hook", "Hook"), ("problem", "Problem"), ("feature", "Feature + screenshot"), ("stat", "Big number"),
                       ("quote", "Customer quote"), ("cta", "Call to action")]
BEATS = [("hook", "Hook"), ("tension", "Tension"), ("turn", "Turn"), ("proof", "Proof / how"), ("cta", "Call to action")]


def voice_choices() -> dict:
    """The voices a video can speak in, for _voice_select.html: any cloned voices first (Chatterbox), then the
    Microsoft Edge neural voices. "values" is what a submitted form may choose."""
    own = [(f"clone:{v.pk}", f"{v.name}{' (default)' if v.is_default else ''}") for v in StudioVoice.objects.all()]
    groups = [("Microsoft Edge (Recommended)", list(VOICE_CHOICES))]
    if own:
        groups.insert(0, ("My voices · Chatterbox", own + [("chatterbox", "Chatterbox's own voice")]))
    else:
        groups.append(("Chatterbox", [("chatterbox", "Chatterbox's own voice")]))
    default = next((name for v, name in own if name.endswith("(default)")), "")
    return {"groups": groups, "values": {v for _, opts in groups for v, _ in opts} | {""},
            "auto": f"{default.removesuffix(' (default)')} (your default voice)" if default
            else "Andrew · warm natural narrator (auto by language)"}


STALL_AFTER = timedelta(minutes=5)


def production_context() -> dict:
    """What is being made right now, what just finished, and what failed (for the "In production" strip)."""
    now = timezone.now()
    S = CreativeAsset.Status
    rows = list(CreativeAsset.objects.filter(
        Q(status__in=[S.QUEUED, S.SCRIPTING, S.RENDERING])
        | Q(status=S.DRAFT, autopilot=True, kind=CreativeAsset.Kind.PRODUCT)  # waiting for the user's screenshots
        | Q(status=S.DONE, autopilot=True, updated_at__gte=now - timedelta(minutes=15))
        | Q(status=S.FAILED, updated_at__gte=now - timedelta(hours=24))
    ).order_by("updated_at")[:12])
    queued = [a for a in rows if a.status == S.QUEUED]
    for position, a in enumerate(queued, 1):
        a.position = position
    working = any(a.status in (S.SCRIPTING, S.RENDERING) for a in rows)
    order = {"script": 0, "render": 0, "edit": 1, "review": 1, "done": 1, "failed": 2}
    rows.sort(key=lambda a: order.get(a.stage, 3))
    return {"production": rows, "production_busy": bool(queued) or working,
            "production_stalled": bool(queued) and not working and now - queued[0].updated_at > STALL_AFTER}


class StudioView(RoleRequiredMixin):
    role, edit_role = VIEWER, AGENT

    def get_context_data(self, **kwargs):
        user = self.request.user
        return super().get_context_data(
            can_edit=has_role(user, AGENT), is_admin=has_role(user, ADMIN),
            ideas_waiting=ContentIdea.objects.filter(status=ContentIdea.Status.PENDING).count(),
            reviews_waiting=CreativeAsset.objects.filter(review=CreativeAsset.Review.PENDING).count(), **kwargs)


def reviewed(qs, review: str):
    """Needs review = made from an idea, waiting for you. Approved = yours to use: approved by you, or finished
    from your own brief (hand-made pieces skip review)."""
    if review == CreativeAsset.Review.PENDING:
        return qs.filter(review=review)
    if review == CreativeAsset.Review.APPROVED:
        return qs.filter(Q(review=review) | Q(review="", status=CreativeAsset.Status.DONE))
    return qs


class AssetListView(StudioView, ListView):
    template_name = "creative_studio/asset_list.html"
    context_object_name = "assets"
    paginate_by = 24

    def get_queryset(self):
        qs = CreativeAsset.objects.select_related("created_by")
        if (kind := self.request.GET.get("kind", "")) in CreativeAsset.Kind.values:
            qs = qs.filter(kind=kind)
        if q := self.request.GET.get("q", "").strip():
            qs = qs.filter(title__icontains=q)
        return reviewed(qs, self.request.GET.get("review", ""))

    VIEWS = {  # (title, subtitle, empty-state title, empty-state text) per filter
        "pending": ("Needs review", "Content made from approved ideas. Open one to approve it or ask for a rework.",
                    "Nothing waiting for review", "Approve an idea and it shows up here once it is made."),
        "approved": ("Approved", "Your finished content: everything you approved plus what you made from your own brief. Ready to download and post.",
                     "Nothing approved yet", "Approve content from Needs review, or make something from a brief, and it shows up here."),
        "video": ("Short videos", "", "No videos yet", "Write a brief on Everything, or approve a video idea."),
        "product": ("SaaS product videos", "Explainers for a software product: hook, problem, features with an app mockup, proof, call to action.",
                    "No product videos yet", "Pick “SaaS product video” on Everything and describe the product."),
        "image": ("Images", "", "No images yet", "Write a brief on Everything, or approve an image idea."),
        "pack": ("Content packs", "One script, three outputs: a long video, a short and a carousel, in one matching look.",
                 "No content packs yet", "Pick “Content pack” on Everything and write a brief."),
    }

    def get_context_data(self, **kwargs):
        g = self.request.GET
        view = self.VIEWS.get(g.get("review", "")) or self.VIEWS.get(g.get("kind", ""))
        base = reviewed(CreativeAsset.objects.all(), g.get("review", ""))
        counts = dict(base.values_list("kind").annotate(n=Count("id")))
        return super().get_context_data(
            **production_context(),
            kind_chips=[(k, label, counts.get(k, 0)) for k, label in CreativeAsset.Kind.choices], total_count=sum(counts.values()),
            view=view, filtered=bool(view or g.get("q")), themes=CreativeAsset.Theme.choices,
            kinds=CreativeAsset.Kind.choices, formats=CreativeAsset.Format.choices, voices=voice_choices(),
            renderers=CreativeAsset.Renderer.choices,
            kind_filter=self.request.GET.get("kind", ""), review_filter=self.request.GET.get("review", ""),
            q=self.request.GET.get("q", "").strip(), **kwargs)

    def post(self, request):
        p = request.POST
        kind, fmt = p.get("kind", ""), p.get("format", "")
        title, brief = p.get("title", "").strip()[:200], p.get("brief", "").strip()[:4000]
        if kind not in CreativeAsset.Kind.values or not title or not brief:
            messages.error(request, "Pick what to make, give it a title and describe it.")
            return redirect("creative_studio:assets")
        parts = pack_parts(p) if kind == CreativeAsset.Kind.PACK else {}
        if kind == CreativeAsset.Kind.PACK:
            fmt = CreativeAsset.Format.LANDSCAPE
            if not any(parts.values()):
                messages.error(request, "Switch on at least one part: long video, short or images.")
                return redirect("creative_studio:assets")
        elif fmt not in CreativeAsset.Format.values:
            fmt = CreativeAsset.Format.PORTRAIT if kind == CreativeAsset.Kind.IMAGE else CreativeAsset.Format.STORY
        voice = p.get("voice", "") if p.get("voice", "") in voice_choices()["values"] else ""
        renderer = p.get("renderer", "") if p.get("renderer", "") in CreativeAsset.Renderer.values else CreativeAsset.Renderer.BOTH
        theme = p.get("theme") if p.get("theme") in CreativeAsset.Theme.values else CreativeAsset.Theme.LIGHT
        asset = CreativeAsset.objects.create(kind=kind, format=fmt, title=title, brief=brief, voice=voice,
                                             renderer=renderer, theme=theme, created_by=request.user, **parts)
        queue_script(asset)
        log_event(request, app="creative_studio", action="asset.create", target_label=title, target_url=f"/creative-studio/{asset.pk}/")
        return redirect("creative_studio:asset", asset.pk)


SLIDE_TYPES = [("cover", "Cover"), ("point", "Point"), ("stat", "Big number"), ("quote", "Quote"), ("cta", "Call to action")]
PACK_PARTS = ("make_long", "make_short", "make_images")
MOOD_LABELS = {"base": "Normal", "sky": "Sky (big reveal)", "dark": "Dark (dramatic line)"}


def pack_parts(post) -> dict[str, bool]:
    """Which pack outputs the form switched on (checkboxes)."""
    return {f: bool(post.get(f)) for f in PACK_PARTS}


def _rows(post, prefix: str, fields: tuple[str, ...]) -> list[dict]:
    """scene_text_0, scene_voiceover_0, … → [{"text": …, "voiceover": …}, …] in index order."""
    count = 1 + max((int(k.rsplit("_", 1)[1]) for k in post if k.startswith(prefix) and k.rsplit("_", 1)[1].isdigit()), default=-1)
    return [{f: post.get(f"{prefix}{f}_{i}", "") for f in fields} for i in range(count)]


class AssetDetailView(StudioView, ActionsMixin, DetailView):
    template_name = "creative_studio/asset_detail.html"
    context_object_name = "asset"
    queryset = CreativeAsset.objects.select_related("created_by")
    action_exceptions = (ValueError,)

    def get_context_data(self, **kwargs):
        asset = self.object
        s = asset.script = normalized(asset)  # show older scripts in today's editor
        blank = {"type": "feature", "beat": "proof", "voiceover": "", "screen": ""}
        source = s.get("beats") or s.get("scenes") or s.get("slides") or []
        rows = [{**r, "visual_text": "\n".join((r.get("visual") or {}).get("lines") or [])} for r in source]
        if asset.kind == CreativeAsset.Kind.IMAGE:
            blank = {"type": "point", "title": "", "body": "", "value": ""}
        elif asset.kind == CreativeAsset.Kind.PACK:
            blank = {"say": "", "title": "", "visual": {"type": "none", "lines": []}, "visual_text": "", "short": False, "mood": "base"}
        rows += [blank] * EXTRA_ROWS
        have = images_by_slot(asset)
        slots = [{**slot, "image": have.get(slot["slot"])} for slot in image_slots(asset)]
        return super().get_context_data(rows=rows, hashtags=" ".join(s.get("hashtags", [])), voices=voice_choices(),
                                        renderers=CreativeAsset.Renderer.choices,
                                        scene_types=PRODUCT_SCENE_TYPES, beats=BEATS, slide_types=SLIDE_TYPES, slots=slots,
                                        tracks=MusicTrack.objects.all(), themes=CreativeAsset.Theme.choices,
                                        visual_types=[(k, label, how) for k, (label, how) in VISUALS.items()],
                                        visual_hints={k: how for k, (_, how) in VISUALS.items()},
                                        slide_numbers=range(1, asset.slide_count + 1) if asset.is_pack else [],
                                        moods=[(m, MOOD_LABELS[m]) for m in MOODS],
                                        slide_count=asset.slide_count if asset.is_pack else len(s.get("slides", [])) if asset.output else 0,
                                        missing=[x for x in slots if x["recommended"] and not x["image"]],
                                        can_delete=self.can_delete(), **kwargs)

    def handle_action_error(self, request, exc):
        messages.error(request, f"Not saved: {exc}")
        return redirect("creative_studio:asset", self.object.pk)

    def can_delete(self) -> bool:
        return has_role(self.request.user, ADMIN) or self.object.created_by_id == self.request.user.pk

    def _guard(self):
        if self.object.busy:
            raise ValueError("it is still working; wait until it finishes.")

    def post_save_script(self):
        self._guard()
        p, kind = self.request.POST, self.object.kind
        data = {"caption": p.get("caption", ""), "hashtags": p.get("hashtags", "").split(), "cta": p.get("cta", "")}
        if kind == CreativeAsset.Kind.PACK:
            beats = _rows(p, "beat_", ("say", "title", "vtype", "vlines", "short", "mood"))
            data.update({"topic": p.get("topic", ""), "beats": [
                {"say": b["say"], "title": b["title"], "visual": {"type": b["vtype"] or "none", "lines": b["vlines"].splitlines()},
                 "short": b["short"] == "on", "mood": b["mood"]} for b in beats]})
            data.update({k: self.object.script[k] for k in PACK_STATE if k in self.object.script})
            parts = pack_parts(p)
            if not any(parts.values()):
                raise ValueError("switch on at least one part: long video, short or images.")
            for f, on in parts.items():
                setattr(self.object, f, on)
            if p.get("theme") in CreativeAsset.Theme.values:
                self.object.theme = p["theme"]
        elif kind in (CreativeAsset.Kind.VIDEO, CreativeAsset.Kind.PRODUCT):
            fields = ("type", "voiceover", "screen") if kind == CreativeAsset.Kind.PRODUCT else ("beat", "voiceover")
            data.update({"product": p.get("product", ""), "style": p.get("style", ""), "scenes": _rows(p, "scene_", fields)})
            data.update({k: self.object.script[k] for k in VIDEO_STATE if k in self.object.script})
        elif kind == CreativeAsset.Kind.IMAGE:
            data.update({"image_prompt": p.get("image_prompt", ""), "slides": _rows(p, "slide_", ("type", "title", "body", "value"))})
        self.object.script = clean_script(kind, data)
        if p.get("voice", "") in voice_choices()["values"]:
            self.object.voice = p.get("voice", "")
        if p.get("renderer", "") in CreativeAsset.Renderer.values:
            self.object.renderer = p["renderer"]
        music = p.get("music", self.object.music)
        if music in ("auto", "none", "builtin") or (music.isdigit() and MusicTrack.objects.filter(pk=music).exists()):
            self.object.music = music
        self.object.status = CreativeAsset.Status.DRAFT
        self.object.save(update_fields=["script", "voice", "renderer", "music", "theme", *PACK_PARTS, "status", "updated_at"])
        if p.get("then") == "render":
            return self.post_render()
        messages.success(self.request, "Script saved.")
        return redirect("creative_studio:asset", self.object.pk)

    def post_queue_again(self):
        queue_again(self.object)
        log_event(self.request, app="creative_studio", action="asset.requeue", target_label=self.object.title,
                  target_url=f"/creative-studio/{self.object.pk}/")
        messages.success(self.request, "Sent to the worker again.")
        return redirect("creative_studio:asset", self.object.pk)

    def post_rewrite(self):
        self._guard()
        queue_script(self.object)
        return redirect("creative_studio:asset", self.object.pk)

    def post_render(self):
        self._guard()
        if not self.object.script:
            raise ValueError("write the script first.")
        queue_render(self.object)
        log_event(self.request, app="creative_studio", action="asset.render", target_label=self.object.title,
                  target_url=f"/creative-studio/{self.object.pk}/")
        return redirect("creative_studio:asset", self.object.pk)

    def post_upload_image(self):
        slot = self.request.POST.get("slot", "")
        upload = self.request.FILES.get("file")
        if slot not in {x["slot"] for x in image_slots(self.object)} or upload is None:
            raise ValueError("pick a picture for one of the listed slots.")
        ext = check_image(upload)
        old = AssetImage.objects.filter(asset=self.object, slot=slot).first()
        if old:
            old.delete()  # its file goes too (post_delete signal)
        image = AssetImage(asset=self.object, slot=slot)
        image.file.save(f"{self.object.pk}-{slot}.{ext}", upload, save=True)
        messages.success(self.request, "Picture added. Render again to use it.")
        return redirect(reverse("creative_studio:asset", args=[self.object.pk]) + "#pictures")

    def post_remove_image(self):
        AssetImage.objects.filter(asset=self.object, slot=self.request.POST.get("slot", "")).delete()
        return redirect(reverse("creative_studio:asset", args=[self.object.pk]) + "#pictures")

    def post_approve_content(self):
        if self.object.review != CreativeAsset.Review.PENDING:
            raise ValueError("only content waiting for review can be approved.")
        self.object.review = CreativeAsset.Review.APPROVED
        self.object.save(update_fields=["review", "updated_at"])
        log_event(self.request, app="creative_studio", action="asset.approve", target_label=self.object.title,
                  target_url=f"/creative-studio/{self.object.pk}/")
        messages.success(self.request, "Approved. It is ready to publish.")
        return redirect("creative_studio:asset", self.object.pk)

    def post_rework(self):
        self._guard()
        request_rework(self.object, self.request.POST.get("feedback", ""))
        log_event(self.request, app="creative_studio", action="asset.rework", target_label=self.object.title,
                  target_url=f"/creative-studio/{self.object.pk}/")
        messages.success(self.request, "Sent back for rework. It comes back for review when it is ready.")
        return redirect("creative_studio:asset", self.object.pk)

    def post_delete(self):
        if not self.can_delete():
            raise PermissionDenied("Only the creator or an Admin can delete this.")
        title = self.object.title
        self.object.delete()
        log_event(self.request, app="creative_studio", action="asset.delete", target_label=title)
        messages.success(self.request, f"\"{title}\" deleted.")
        return redirect("creative_studio:assets")


RESEARCH_GRACE = timedelta(minutes=3)  # after a click the worker may take a moment to pick the job up


class IdeasView(StudioView, ListView):
    """Research results: approve an idea (pick pack / video / image) to queue it, or reject it."""
    template_name = "creative_studio/ideas.html"
    context_object_name = "ideas"
    paginate_by = 30

    def get_queryset(self):
        status = self.request.GET.get("status", ContentIdea.Status.PENDING)
        qs = ContentIdea.objects.select_related("asset", "reviewed_by")
        return qs.filter(status=status) if status in ContentIdea.Status.values else qs

    def researching(self) -> bool:
        from core.models import JobRunLog

        now = timezone.now()
        if JobRunLog.objects.filter(job_name="research_task", status=JobRunLog.Status.RUNNING,
                                    started_at__gte=now - timedelta(minutes=10)).exists():
            return True
        clicked = self.request.session.get("research_clicked_at")
        if not clicked or now - datetime.fromisoformat(clicked) > RESEARCH_GRACE:
            return False
        return not JobRunLog.objects.filter(job_name="research_task", started_at__gte=datetime.fromisoformat(clicked)).exists()

    def get_context_data(self, **kwargs):
        from hello_guy_ai.models import AIConfig

        from creative_studio.research import research_topics

        last = ContentIdea.objects.order_by("-created_at").values_list("created_at", flat=True).first()
        return super().get_context_data(
            **production_context(),
            status_filter=self.request.GET.get("status", ContentIdea.Status.PENDING), statuses=ContentIdea.Status.choices,
            kinds=CreativeAsset.Kind.choices, formats=CreativeAsset.Format.choices, researching=self.researching(),
            topics=research_topics(), youtube_on=bool(AIConfig.get_solo().youtube_api_key()), last_research=last, **kwargs)

    def post(self, request):
        action = request.POST.get("action", "")
        if action == "research":
            research_task.send(ContentIdea.Origin.MANUAL)
            request.session["research_clicked_at"] = timezone.now().isoformat()
            log_event(request, app="creative_studio", action="ideas.research", target_label="Find ideas")
            messages.success(request, "Researching news and YouTube… new ideas appear here in about a minute.")
            return redirect("creative_studio:ideas")
        idea = get_object_or_404(ContentIdea, pk=int_or(request.POST.get("idea_id")))
        if action == "approve":
            try:
                asset = approve_idea(idea, request.user, kind=request.POST.get("kind", ""), fmt=request.POST.get("format", ""),
                                     title=request.POST.get("title", ""), angle=request.POST.get("angle", ""))
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect("creative_studio:ideas")
            log_event(request, app="creative_studio", action="idea.approve", target_label=idea.title,
                      target_url=f"/creative-studio/{asset.pk}/")
            messages.success(request, f"Queued “{asset.title}” as {asset.get_kind_display().lower()}. "
                                      "It comes back for your review when it is made.")
        elif action == "reject" and idea.status == ContentIdea.Status.PENDING:
            idea.status, idea.reviewed_by, idea.reviewed_at = ContentIdea.Status.REJECTED, request.user, timezone.now()
            idea.save(update_fields=["status", "reviewed_by", "reviewed_at"])
            messages.success(request, "Idea rejected. Similar ideas will not be suggested again.")
        return redirect(f"{reverse('creative_studio:ideas')}?status={request.GET.get('status', 'pending')}")


class ProductionView(StudioView, TemplateView):
    """The "In production" strip on its own, polled by the page every few seconds while something is being made."""
    template_name = "creative_studio/_production.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(**production_context(), **kwargs)


class ThumbView(StudioView, View):
    """A small JPEG for gallery cards: a frame of the video, or the poster's first slide. Made once, then cached."""

    def get(self, request, pk: int):
        from pathlib import Path

        from django.conf import settings

        from creative_studio.render import _seconds, slides_from_output

        asset = get_object_or_404(CreativeAsset, pk=pk)
        if not asset.has_output:
            raise Http404("No thumbnail.")
        video = asset.preview_video
        cache = Path(settings.MEDIA_ROOT) / "creative_studio" / "thumbs" / f"{asset.pk}-{int(asset.updated_at.timestamp())}.jpg"
        if not cache.exists():
            cache.parent.mkdir(parents=True, exist_ok=True)
            if video:
                if asset.duration is None:
                    asset.duration = _seconds(Path(video.path))
                    CreativeAsset.objects.filter(pk=asset.pk).update(duration=asset.duration)  # keeps updated_at, so the cache key holds
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(min(1.8, (asset.duration or 2) / 2)), "-i", video.path,
                                "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", str(cache)], capture_output=True, timeout=60)
            else:
                from PIL import Image

                img = Image.open(io.BytesIO(slides_from_output(asset)[0])).convert("RGB")
                img.thumbnail((640, 800))
                img.save(cache, "JPEG", quality=82)
        if not cache.exists():
            raise Http404("Could not make a thumbnail.")
        return FileResponse(open(cache, "rb"), content_type="image/jpeg")


class SlideView(StudioView, View):
    """One slide of a rendered poster carousel (or the single poster), for previews and single downloads."""

    def get(self, request, pk: int, n: int):
        from creative_studio.render import slides_from_output

        slides = slides_from_output(get_object_or_404(CreativeAsset, pk=pk))
        if not 1 <= n <= len(slides):
            raise Http404("No such slide.")
        response = HttpResponse(slides[n - 1], content_type="image/png")
        if request.GET.get("download"):
            response["Content-Disposition"] = f'attachment; filename="slide-{n:02d}.png"'
        return response


class AssetImageView(StudioView, View):
    def get(self, request, pk: int, slot: str):
        image = get_object_or_404(AssetImage, asset_id=pk, slot=slot)
        return FileResponse(image.file.open("rb"), content_type=mimetypes.guess_type(image.file.name)[0] or "image/png")


class MusicView(StudioView, ListView):
    """Background music for videos: upload tracks you may use, pick the default, preview the built-in one."""
    template_name = "creative_studio/music.html"
    context_object_name = "tracks"
    model = MusicTrack

    def post(self, request):
        action = request.POST.get("action", "")
        if action == "upload":
            upload, title = request.FILES.get("file"), request.POST.get("title", "").strip()[:120]
            try:
                if upload is None:
                    raise ValueError("Pick a music file.")
                check_music(upload)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect("creative_studio:music")
            track = MusicTrack(title=title or upload.name.rsplit(".", 1)[0][:120], created_by=request.user,
                               is_default=not MusicTrack.objects.exists() or bool(request.POST.get("is_default")))
            track.file.save(upload.name, upload, save=True)
            log_event(request, app="creative_studio", action="music.upload", target_label=track.title)
            messages.success(request, f"“{track.title}” added." + (" It is the default now." if track.is_default else ""))
        else:
            track = get_object_or_404(MusicTrack, pk=int_or(request.POST.get("track_id")))
            if action == "default":
                track.is_default = True
                track.save()
                messages.success(request, f"“{track.title}” is the default music now.")
            elif action == "delete":
                CreativeAsset.objects.filter(music=str(track.pk)).update(music="auto")
                track.delete()
                messages.success(request, "Track removed. Videos that used it use the default now.")
        return redirect("creative_studio:music")


class MusicFileView(StudioView, View):
    def get(self, request, pk: str):
        from creative_studio.sounds import builtin_sound

        if pk == "builtin":
            return FileResponse(open(builtin_sound("music"), "rb"), content_type="audio/mpeg")
        track = get_object_or_404(MusicTrack, pk=int_or(pk))
        return FileResponse(track.file.open("rb"), content_type=mimetypes.guess_type(track.file.name)[0] or "audio/mpeg")


class VoicesView(StudioView, ListView):
    """Voices Chatterbox can speak in, cloned from a recording: yours, or one you have permission to use."""
    template_name = "creative_studio/voices.html"
    context_object_name = "voices"
    model = StudioVoice

    def get_context_data(self, **kwargs):
        from creative_studio.narrator import chatterbox_online, chatterbox_url

        return super().get_context_data(online=chatterbox_online(), server_url=chatterbox_url(), **kwargs)

    def post(self, request):
        action = request.POST.get("action", "")
        if action == "upload":
            upload, name = request.FILES.get("file"), request.POST.get("name", "").strip()[:80]
            try:
                if upload is None:
                    raise ValueError("Pick a recording.")
                if not request.POST.get("consent"):
                    raise ValueError("Confirm that this is your voice or that you have the speaker's permission.")
                wav = voice_sample(upload)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect("creative_studio:voices")
            voice = StudioVoice(name=name or "My voice", created_by=request.user,
                                is_default=not StudioVoice.objects.exists() or bool(request.POST.get("is_default")))
            voice.sample.save("voice.wav", ContentFile(wav), save=True)
            log_event(request, app="creative_studio", action="voice.add", target_label=voice.name)
            messages.success(request, f"“{voice.name}” added." + (" New videos speak in it now." if voice.is_default else ""))
        else:
            voice = get_object_or_404(StudioVoice, pk=int_or(request.POST.get("voice_id")))
            if action == "default":
                voice.is_default = True
                voice.save()
                messages.success(request, f"New videos speak in “{voice.name}” now.")
            elif action == "delete":
                CreativeAsset.objects.filter(voice=f"clone:{voice.pk}").update(voice="")
                voice.delete()
                log_event(request, app="creative_studio", action="voice.delete", target_label=voice.name)
                messages.success(request, "Voice removed. Videos that used it use the default voice now.")
        return redirect("creative_studio:voices")


class VoiceFileView(StudioView, View):
    """?hear=1 speaks a sample line in the cloned voice (Chatterbox, a few seconds); otherwise the recording itself."""

    def get(self, request, pk: int):
        from creative_studio.narrator import VoiceError, narrate

        voice = get_object_or_404(StudioVoice, pk=pk)
        if not request.GET.get("hear"):
            return FileResponse(voice.sample.open("rb"), content_type="audio/wav")
        with tempfile.TemporaryDirectory() as d:
            try:
                narrate(["Hi, this is how your videos will sound. Clear, warm, and ready to post."], f"clone:{pk}",
                        Path(d) / "hear.wav")
            except VoiceError as exc:
                return HttpResponse(str(exc), status=503, content_type="text/plain")
            return HttpResponse((Path(d) / "hear.wav").read_bytes(), content_type="audio/wav")


class SkillsView(StudioView, TemplateView):
    """The playbooks the AI follows when it writes each kind of content (like Claude Code skills). Admins can edit them."""
    template_name = "creative_studio/skills.html"

    def get_context_data(self, **kwargs):
        edited = {sk.kind: sk for sk in StudioSkill.objects.select_related("updated_by")}
        skills = [{"kind": kind, "label": label, "edited": edited.get(kind),
                   "content": edited[kind].content if kind in edited else builtin_skill(kind)}
                  for kind, label in CreativeAsset.Kind.choices]
        return super().get_context_data(skills=skills, **kwargs)

    def post(self, request):
        if not has_role(request.user, ADMIN):
            raise PermissionDenied("Only an Admin can change the skills.")
        kind = request.POST.get("kind", "")
        if kind not in CreativeAsset.Kind.values:
            return redirect("creative_studio:skills")
        if request.POST.get("action") == "reset":
            StudioSkill.objects.filter(kind=kind).delete()
            messages.success(request, "Back to the built-in skill.")
        else:
            content = request.POST.get("content", "").strip()[:20000]
            if not content:
                messages.error(request, "A skill cannot be empty. Use “Reset to built-in” instead.")
                return redirect(f"{reverse('creative_studio:skills')}#{kind}")
            StudioSkill.objects.update_or_create(kind=kind, defaults={"content": content, "updated_by": request.user})
            log_event(request, app="creative_studio", action="skill.edit", target_label=kind)
            messages.success(request, "Skill saved. New scripts follow it.")
        return redirect(f"{reverse('creative_studio:skills')}#{kind}")


class AssetFileView(StudioView, View):
    """Serves the rendered file to signed-in team members (media is not public)."""

    PARTS = {"long": "output", "short": "short_output", "images": "images_output"}

    def get(self, request, pk: int):
        asset = get_object_or_404(CreativeAsset, pk=pk)
        field = getattr(asset, self.PARTS.get(request.GET.get("part", "long"), "output"))
        if not field:
            raise Http404("Not rendered yet.")
        name = field.name.rsplit("/", 1)[-1]
        return FileResponse(field.open("rb"), as_attachment=bool(request.GET.get("download")), filename=name,
                            content_type=mimetypes.guess_type(name)[0] or "application/octet-stream")
