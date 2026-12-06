"""Tests for voice STT (MLX Whisper) and TTS (Edge TTS) service and endpoints."""

from __future__ import annotations

import types
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from hello_guy_ai.services import voice


def test_clean_text_for_speech_strips_markdown() -> None:
    raw = "## Today's Leads\nYou have **12 leads** in [CRM](https://example.com) and `status=new`.\n```sql\nSELECT 1;\n```"
    cleaned = voice.clean_text_for_speech(raw)
    assert "**" not in cleaned
    assert "##" not in cleaned
    assert "https://example.com" not in cleaned
    assert "SELECT 1" not in cleaned
    assert "12 leads" in cleaned
    assert "CRM" in cleaned


@pytest.mark.django_db
def test_detect_voice_by_script_and_override() -> None:
    assert voice.detect_voice("આજના કુલ 5 લીડ્સ છે.") == "gu-IN-DhwaniNeural"
    assert voice.detect_voice("आज के कुल 5 लीड्स हैं।") == "hi-IN-SwaraNeural"
    assert voice.detect_voice("You have 5 leads today.") == "en-GB-SoniaNeural"
    assert voice.detect_voice("Hello", requested_voice="en-IN-NeerjaNeural") == "en-IN-NeerjaNeural"
    assert voice.detect_voice("Hello", requested_voice="invalid-voice") == "en-GB-SoniaNeural"


@pytest.mark.django_db
def test_language_voices_come_from_ai_settings() -> None:
    from hello_guy_ai.models import AIConfig

    cfg = AIConfig.get_solo()
    cfg.tts_voice_en = "en-IN-PrabhatNeural"
    cfg.save()
    assert voice.detect_voice("You have 5 leads today.") == "en-IN-PrabhatNeural"
    assert voice.detect_voice("Hi", voices={"en": "en-US-GuyNeural", "hi": "", "gu": ""}) == "en-US-GuyNeural"


def test_transcribe_audio_validates_empty_and_size() -> None:
    with pytest.raises(ValueError, match="empty"):
        voice.transcribe_audio(b"")

    with pytest.raises(ValueError, match="25 MB"):
        voice.transcribe_audio(b"x" * (voice.MAX_AUDIO_BYTES + 1))


def test_transcribe_audio_calls_ffmpeg_and_mlx_whisper() -> None:
    fake_mlx = types.SimpleNamespace(
        transcribe=MagicMock(return_value={"text": "  aaj ke kitne lead hain  ", "language": "hi"})
    )
    with (
        patch.dict("sys.modules", {"mlx_whisper": fake_mlx}),
        patch.object(voice, "convert_to_wav16k") as mock_convert,
    ):
        result = voice.transcribe_audio(b"fake-webm-bytes", filename="clip.webm")

    mock_convert.assert_called_once()
    fake_mlx.transcribe.assert_called_once()
    assert result == {"text": "aaj ke kitne lead hain", "language": "hi"}


@pytest.mark.django_db
def test_synthesize_speech_returns_audio_bytes() -> None:
    async def fake_stream():
        yield {"type": "audio", "data": b"ID3-mp3-chunk-1"}
        yield {"type": "WordBoundary", "data": None}
        yield {"type": "audio", "data": b"-chunk-2"}

    fake_communicate = MagicMock()
    fake_communicate.stream = fake_stream
    fake_edge_tts = types.SimpleNamespace(Communicate=MagicMock(return_value=fake_communicate))

    with patch.dict("sys.modules", {"edge_tts": fake_edge_tts}):
        audio = voice.synthesize_speech("**5 leads** today!")

    assert audio == b"ID3-mp3-chunk-1-chunk-2"
    fake_edge_tts.Communicate.assert_called_once_with(text="5 leads today!", voice="en-GB-SoniaNeural")


@pytest.mark.django_db
def test_voice_endpoints_require_auth(client) -> None:
    upload = SimpleUploadedFile("clip.webm", b"webm-data", content_type="audio/webm")
    resp = client.post("/api/ai/voice/transcribe", {"file": upload})
    assert resp.status_code in (401, 403)

    resp_speak = client.post("/api/ai/voice/speak", data='{"text":"hello"}', content_type="application/json")
    assert resp_speak.status_code in (401, 403)


@pytest.mark.django_db
def test_voice_endpoints_authenticated(client, django_user_model) -> None:
    user = django_user_model.objects.create_user(username="voice_tester", password="secret", is_staff=True)
    client.force_login(user)

    upload = SimpleUploadedFile("clip.webm", b"webm-data", content_type="audio/webm")
    with patch("hello_guy_ai.api.internal.voice.transcribe_audio", return_value={"text": "hello", "language": "en"}):
        resp = client.post("/api/ai/voice/transcribe", {"file": upload})
    assert resp.status_code == 200
    assert resp.json() == {"text": "hello", "language": "en"}

    with patch("hello_guy_ai.api.internal.voice.synthesize_speech", return_value=b"MP3DATA"):
        resp_speak = client.post("/api/ai/voice/speak", data='{"text":"hello"}', content_type="application/json")
    assert resp_speak.status_code == 200
    assert resp_speak["Content-Type"] == "audio/mpeg"
    assert resp_speak.content == b"MP3DATA"
