"""Regression tests for critical security, RBAC, AI engine, and RAG hardening fixes."""

import json
import sys
import types
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.urls import reverse

from core.roles import ADMIN, AGENT, VIEWER, set_role
from hello_guy_ai.core.prompt import PromptBuilder
from hello_guy_ai.exceptions import NotAllowed
from hello_guy_ai.models import Message, Run, Trigger
from hello_guy_ai.services.agents import resolve_agent
from hello_guy_ai.tests.conftest import FakeLLM, tool_call_stream
from hello_guy_ai.tests.test_engine import crm_user, execute, make_run  # noqa: F401

pytestmark = pytest.mark.django_db
JSON = "application/json"


def test_hello_guy_assistant_requires_staff_and_blocks_viewer(client, user):
    client.force_login(user)
    with pytest.raises(NotAllowed):
        resolve_agent("hello_guy", user)
    res = client.post("/api/ai/threads", {"assistant_id": "hello_guy"}, content_type=JSON)
    assert res.status_code == 403


def test_meeting_livekit_token_blocks_viewer(client, user):
    client.force_login(user)
    res = client.post("/api/ai/meeting/token")
    assert res.status_code == 403


def test_livekit_resolve_meeting_user_never_falls_back_to_first_staff(django_user_model, monkeypatch):
    boss = django_user_model.objects.create_user("boss_lk", password="pw", is_staff=True)
    non_staff = django_user_model.objects.create_user("viewer_lk", password="pw", is_staff=False)
    other_staff = django_user_model.objects.create_user("agent_lk", password="pw", is_staff=True)

    # Stub optional livekit packages so livekit_worker imports cleanly in minimal test envs.
    livekit_mod = types.ModuleType("livekit")
    agents_mod = types.ModuleType("livekit.agents")
    agents_mod.Agent = object
    agents_mod.AgentServer = lambda: types.SimpleNamespace(rtc_session=lambda: (lambda fn: fn))
    agents_mod.AgentSession = object
    agents_mod.JobContext = object
    agents_mod.cli = object()
    agents_mod.llm = types.SimpleNamespace(LLM=object, LLMStream=object, ChatChunk=object, ChoiceDelta=object, ChatContext=object)
    agents_mod.tokenize = types.SimpleNamespace(basic=types.SimpleNamespace(SentenceTokenizer=object))
    agents_mod.tts = types.SimpleNamespace(
        TTS=object,
        ChunkedStream=object,
        AudioEmitter=object,
        TTSCapabilities=object,
    )
    types_mod = types.ModuleType("livekit.agents.types")
    types_mod.APIConnectOptions = object
    types_mod.DEFAULT_API_CONNECT_OPTIONS = None
    plugins_mod = types.ModuleType("livekit.plugins")
    plugins_mod.openai = object
    plugins_mod.silero = object
    for name, mod in [
        ("livekit", livekit_mod),
        ("livekit.agents", agents_mod),
        ("livekit.agents.types", types_mod),
        ("livekit.plugins", plugins_mod),
    ]:
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "hello_guy_ai.livekit_worker", raising=False)

    from hello_guy_ai import livekit_worker

    assert livekit_worker._resolve_meeting_user(f"meeting-{other_staff.pk}-abc123") == other_staff
    assert livekit_worker._resolve_meeting_user(f"meeting-{boss.pk}-xyz") == boss
    assert livekit_worker._resolve_meeting_user(f"meeting-{non_staff.pk}-xyz") is None
    assert livekit_worker._resolve_meeting_user("arbitrary-room") is None
    assert livekit_worker._resolve_meeting_user("meeting-notanid-xyz") is None


def test_console_mutations_require_superuser(client, django_user_model):
    agent = django_user_model.objects.create_user("agent_console", password="pw")
    set_role(agent, AGENT)
    assert agent.is_staff and not agent.is_superuser
    client.force_login(agent)

    assert client.get(reverse("hello_guy_ai_models")).status_code == 403
    assert client.post(reverse("hello_guy_ai_models"), {"action": "create", "name": "x"}).status_code == 403
    assert client.post(reverse("hello_guy_ai_triggers"), {"action": "create", "name": "escalate"}).status_code == 403
    assert client.post(reverse("hello_guy_ai_memory"), {"action": "create", "content": "poison"}).status_code == 403


def test_trigger_blocks_auto_approve_on_external_inbound_models(user):
    from django.contrib.contenttypes.models import ContentType
    from crm.models import EmailMessage

    ct = ContentType.objects.get_for_model(EmailMessage)
    trig = Trigger(
        name="bad_inbound_auto",
        agent_id="demo",
        event=Trigger.Event.CREATED,
        content_type=ct,
        prompt_template="{{ obj.subject }}",
        run_as=user,
        auto_approve=True,
    )
    with pytest.raises(ValidationError) as exc:
        trig.full_clean()
    assert "auto_approve" in exc.value.message_dict


def test_resume_batch_with_deny_skips_partial_approved_side_effects_and_closes_turn(crm_user, monkeypatch):
    from hello_guy_ai.tests.demo_crm.models import Lead

    batch = [
        {"id": "c1", "tool": "db_create", "args": {"model": "demo_crm.lead", "records": [{"name": "A"}]}},
        {"id": "c2", "tool": "db_create", "args": {"model": "demo_crm.lead", "records": [{"name": "B"}]}},
    ]
    from litellm.types.utils import ChatCompletionDeltaToolCall, Delta, Function, ModelResponseStream, StreamingChoices

    calls = [
        ChatCompletionDeltaToolCall(
            id=item["id"], type="function", index=idx, function=Function(name=item["tool"], arguments=json.dumps(item["args"]))
        )
        for idx, item in enumerate(batch)
    ]
    stream = [
        ModelResponseStream(choices=[StreamingChoices(index=0, delta=Delta(role="assistant", tool_calls=calls))]),
        ModelResponseStream(choices=[StreamingChoices(index=0, finish_reason="tool_calls", delta=Delta())]),
    ]
    run = execute(make_run(crm_user), FakeLLM(stream), monkeypatch)
    assert run.status == Run.Status.PAUSED
    Run.objects.filter(pk=run.pk).update(status="queued", answers={"c1": "approve", "c2": "deny"})
    run = execute(run, FakeLLM(), monkeypatch, resume=True)
    assert run.status == Run.Status.SUCCEEDED
    assert Lead.objects.count() == 0
    assert run.thread.messages.order_by("-id").first().role == Message.Role.ASSISTANT


def test_rag_falls_back_to_raw_query_if_rewrite_fails(staff, kb):
    kb.documents.create(title="Services", file="s.txt", status="ready")
    run = make_run(staff, "Tell me pricing")
    Message.objects.create(thread=run.thread, role="user", content="Prior question")
    Message.objects.create(thread=run.thread, role="assistant", content="Prior answer")
    Message.objects.create(thread=run.thread, run=run, role="user", content="Tell me pricing")
    spec = resolve_agent("demo", staff)

    seen_queries = []

    class RecordingRag:
        def search(self, kb_ids, query, top_k, min_score):
            seen_queries.append(query)
            return []

    with patch("hello_guy_ai.core.prompt.litellm.completion", side_effect=RuntimeError("rewrite down")):
        PromptBuilder(run.thread, spec, staff, rag=RecordingRag()).build()
    assert seen_queries == ["Tell me pricing"]
