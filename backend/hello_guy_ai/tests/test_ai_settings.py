"""AI → Settings: voices, STT, calling (secrets kept encrypted), per-agent voice and model."""

from unittest.mock import patch

import pytest
from django.urls import reverse

from hello_guy_ai.models import AgentProfile, AIConfig, LLMModel
from hello_guy_ai.services import meeting

pytestmark = pytest.mark.django_db
URL = "/ai/settings/"


@pytest.fixture
def admin_client(client, django_user_model):
    client.force_login(django_user_model.objects.create_superuser("boss", password="pw"))
    return client


def test_page_renders_with_seeded_agent_profiles(admin_client):
    res = admin_client.get(URL)
    assert res.status_code == 200
    assert AgentProfile.objects.get(agent_id="sales_assistant").voice == "en-GB-RyanNeural"  # from the old dict


def test_staff_cannot_open_it(client, django_user_model):
    client.force_login(django_user_model.objects.create_user("s", password="pw", is_staff=True))
    assert client.get(URL).status_code == 403


def test_save_voices_stt_and_calling_keeps_secrets_encrypted(admin_client, monkeypatch):
    monkeypatch.setenv("LIVEKIT_API_SECRET", "env-secret")
    admin_client.post(URL, {"action": "voices", "tts_voice_en": "en-IN-NeerjaNeural", "tts_voice_hi": "", "tts_voice_gu": ""})
    assert admin_client.post(URL, {"action": "voices", "tts_voice_en": "evil"}).status_code == 302
    admin_client.post(URL, {"action": "stt", "stt_base_url": "https://api.groq.com/openai/v1", "stt_model": "whisper-large-v3",
                            "stt_api_key": "gsk_123"})
    admin_client.post(URL, {"action": "calling", "livekit_url": "wss://x.livekit.cloud", "livekit_public_url": "",
                            "livekit_api_key": "APIkey", "livekit_api_secret": ""})
    cfg = AIConfig.get_solo()
    assert cfg.voice_for("en") == "en-IN-NeerjaNeural" and cfg.voice_for("hi") == "hi-IN-SwaraNeural"
    assert "gsk_123" not in cfg.stt_api_key_encrypted and cfg.effective_stt()["api_key"] == "gsk_123"
    lk = cfg.effective_livekit()
    assert (lk["url"], lk["api_key"], lk["api_secret"]) == ("wss://x.livekit.cloud", "APIkey", "env-secret")  # blank = .env
    admin_client.post(URL, {"action": "stt", "stt_base_url": "", "stt_model": "", "stt_api_key": ""})
    assert AIConfig.get_solo().effective_stt()["api_key"] == "gsk_123"  # blank keeps the saved key


def test_agent_voice_model_and_meeting_membership(admin_client, django_user_model):
    gpt = LLMModel.objects.create(name="GPT", model_id="openai/gpt-4o-mini")
    admin_client.post(URL, {"action": "agent", "agent_id": "sales_assistant", "role": "Closer", "voice": "en-US-GuyNeural",
                            "accent": "#ff0000", "llm": gpt.pk, "in_meeting": "1"})
    admin_client.post(URL, {"action": "agent", "agent_id": "ops_analyst", "role": "", "voice": "", "accent": "", "llm": ""})
    staff = django_user_model.objects.create_superuser("s2", password="pw")
    agents = {a["id"]: a for a in meeting.list_meeting_agents(staff)}
    assert agents["sales_assistant"]["voice"] == "en-US-GuyNeural" and agents["sales_assistant"]["role"] == "Closer"
    assert "ops_analyst" not in agents  # unticked "In meetings"

    from crm.ai_assistants import SalesAssistant
    assert SalesAssistant(user=staff).to_spec([]).model == "openai/gpt-4o-mini"


def test_voice_sample_plays_only_known_voices(admin_client):
    assert admin_client.get(reverse("hello_guy_ai_voice_sample"), {"voice": "x"}).status_code == 400
    with patch("hello_guy_ai.services.voice.synthesize_speech", return_value=b"ID3") as tts:
        res = admin_client.get(reverse("hello_guy_ai_voice_sample"), {"voice": "hi-IN-SwaraNeural"})
    assert res["Content-Type"] == "audio/mpeg" and res.content == b"ID3"
    assert tts.call_args.kwargs["voice"] == "hi-IN-SwaraNeural"
