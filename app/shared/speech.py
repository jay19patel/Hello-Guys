"""Unified Speech (TTS/STT) Port shared across AI Voice, LiveKit, and Creative Studio."""

from typing import Protocol, runtime_checkable


@runtime_checkable
class SpeechPort(Protocol):
    """Eliminates duplicate TTS/STT adapters between modules (ISP/DIP)."""

    async def transcribe(self, audio_bytes: bytes, *, filename: str = "audio.wav") -> str:
        """Convert speech audio bytes to transcript text."""
        ...

    async def synthesize(
        self,
        text: str,
        *,
        voice: str,
        clone_reference_path: str | None = None,
    ) -> bytes:
        """Synthesize spoken audio bytes from text."""
        ...
