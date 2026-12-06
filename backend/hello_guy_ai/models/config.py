"""Global AI settings edited on AI → Settings: voices, speech-to-text, calling, and per-agent voice/model.
Blank fields fall back to the environment (docker-compose / .env), so existing setups keep working."""

import os

from django.db import models

from core.crypto import decrypt, encrypt


class AIConfig(models.Model):
    """One row. Read with AIConfig.get_solo(); use the effective_* helpers, they apply the env fallbacks."""

    tts_voice_en = models.CharField("English voice", max_length=64, blank=True, help_text="Edge TTS voice, e.g. en-IN-NeerjaNeural")
    tts_voice_hi = models.CharField("Hindi voice", max_length=64, blank=True, help_text="e.g. hi-IN-SwaraNeural")
    tts_voice_gu = models.CharField("Gujarati voice", max_length=64, blank=True, help_text="e.g. gu-IN-DhwaniNeural")
    stt_base_url = models.CharField("Speech-to-text URL", max_length=255, blank=True,
                                    help_text="OpenAI-compatible /v1 URL: local MLX Whisper, Groq, OpenAI…")
    stt_model = models.CharField("Speech-to-text model", max_length=100, blank=True, help_text="e.g. whisper-1, whisper-large-v3-turbo")
    stt_api_key_encrypted = models.TextField(blank=True)
    livekit_url = models.CharField("LiveKit server URL", max_length=255, blank=True, help_text="Used by the voice agent, e.g. ws://livekit:7880")
    livekit_public_url = models.CharField("LiveKit URL for browsers", max_length=255, blank=True, help_text="e.g. wss://your-project.livekit.cloud")
    livekit_api_key = models.CharField("LiveKit API key", max_length=128, blank=True)
    livekit_api_secret_encrypted = models.TextField(blank=True)
    research_topics = models.TextField(blank=True, help_text="Creative Studio research keywords, one per line, "
                                       "e.g. AI chatbot for clinics. Blank: your CMS solutions and CRM services")
    youtube_api_key_encrypted = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "AI settings"
        verbose_name_plural = "AI settings"

    def __str__(self) -> str:
        return "AI settings"

    @classmethod
    def get_solo(cls) -> "AIConfig":
        return cls.objects.order_by("pk").first() or cls.objects.get_or_create(pk=1)[0]  # fixed pk: race-safe

    def set_secret(self, field: str, value: str) -> None:
        setattr(self, f"{field}_encrypted", encrypt(value.strip()) if value.strip() else "")

    def _secret(self, field: str) -> str:
        raw = getattr(self, f"{field}_encrypted")
        return decrypt(raw) if raw else ""

    # Effective values: this row first, then the environment, then a working local default.
    def voice_for(self, lang: str) -> str:
        own = {"en": self.tts_voice_en, "hi": self.tts_voice_hi, "gu": self.tts_voice_gu}[lang]
        env = {"en": ("HG_TTS_ENGLISH_VOICE", "en-GB-SoniaNeural"), "hi": ("HG_TTS_HINDI_VOICE", "hi-IN-SwaraNeural"),
               "gu": ("HG_TTS_GUJARATI_VOICE", "gu-IN-DhwaniNeural")}[lang]
        return own or os.environ.get(*env)

    def effective_stt(self) -> dict[str, str]:
        return {
            "base_url": self.stt_base_url or os.environ.get("STT_BASE_URL", "http://host.docker.internal:8090/v1"),
            "model": self.stt_model or os.environ.get("STT_MODEL", "whisper-1"),
            "api_key": self._secret("stt_api_key") or os.environ.get("STT_API_KEY", "local-mlx"),
        }

    def youtube_api_key(self) -> str:
        return self._secret("youtube_api_key") or os.environ.get("YOUTUBE_API_KEY", "")

    def effective_livekit(self) -> dict[str, str]:
        from django.conf import settings

        return {
            "url": self.livekit_url or os.environ.get("LIVEKIT_URL", "ws://livekit:7880"),
            "public_url": self.livekit_public_url or os.environ.get("LIVEKIT_PUBLIC_URL", "ws://127.0.0.1:7880"),
            "api_key": self.livekit_api_key or os.environ.get("LIVEKIT_API_KEY") or getattr(settings, "LIVEKIT_API_KEY", ""),
            "api_secret": self._secret("livekit_api_secret") or os.environ.get("LIVEKIT_API_SECRET")
            or getattr(settings, "LIVEKIT_API_SECRET", ""),
        }


class AgentProfile(models.Model):
    """Per-assistant settings that are not code: its voice, accent colour, meeting role, and an LLM override."""

    agent_id = models.CharField(max_length=64, unique=True)
    role = models.CharField(max_length=100, blank=True, help_text="Shown in meetings, e.g. Sales & CRM Lead")
    voice = models.CharField(max_length=64, blank=True, help_text="Edge TTS voice. Blank: the language default")
    accent = models.CharField(max_length=7, blank=True, help_text="Hex colour, e.g. #4f46e5")
    llm = models.ForeignKey("LLMModel", on_delete=models.SET_NULL, null=True, blank=True, limit_choices_to={"kind": "chat"},
                            help_text="Overrides the assistant's model. Blank: its own or the default model")
    in_meeting = models.BooleanField(default=True, help_text="Joins Meeting with AI")

    class Meta:
        ordering = ("agent_id",)

    def __str__(self) -> str:
        return self.agent_id
