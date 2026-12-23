"""Meeting audio: private storage, and speech to text in the background worker."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

import structlog
from sqlalchemy import or_, select, update

from app.core.base_service import BaseService
from app.core.exceptions import NotFoundError, ValidationError
from app.core.storage import StoragePort
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.crm.models.crm_models import MeetingRecording, MeetingTranscript
from app.modules.crm.services.meeting_service import TranscriptParser

logger = structlog.get_logger(__name__)

# The type sent to the browser comes from here, never from the uploader.
AUDIO_TYPES = {
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".wav": "audio/wav",
}
# Longer than the worker's one-hour job limit: past this the worker died, so try again.
STUCK_AFTER = timedelta(minutes=70)


class SpeechToText(Protocol):
    async def transcribe_with_language(
        self, audio_bytes: bytes, *, filename: str = ..., language: str = ...
    ) -> dict[str, str]: ...


def _waiting() -> Any:
    return or_(
        MeetingRecording.status == "queued",
        (MeetingRecording.status == "processing")
        & (MeetingRecording.started_at < datetime.now(UTC) - STUCK_AFTER),
    )


class RecordingService(BaseService):
    """Callers check that the person may open the meeting before using these."""

    def __init__(self, *, uow: SQLAlchemyUnitOfWork, storage: StoragePort) -> None:
        self._uow = uow
        self._storage = storage

    async def add(
        self, *, meeting_id: int, filename: str, content: bytes, user_id: int, to_text: bool
    ) -> MeetingRecording:
        ext = Path(filename).suffix.lower()
        if ext not in AUDIO_TYPES:
            raise ValidationError(
                "Upload an audio file: mp3, m4a, wav, ogg or webm.", code="crm.bad_audio"
            )
        if not content:
            raise ValidationError("The recording is empty.", code="crm.empty_audio")
        path = f"meetings/{meeting_id}/{uuid4().hex}{ext}"
        await self._storage.save_bytes(path, content, content_type=AUDIO_TYPES[ext])
        rec = MeetingRecording(
            meeting_id=meeting_id,
            file_path=path,
            size_bytes=len(content),
            status="queued" if to_text else "stored",
            uploaded_by_id=user_id,
        )
        self._uow.session.add(rec)
        try:
            await self._uow.commit()
        except Exception:
            await self._storage.delete(path)
            raise
        return rec

    async def get(self, recording_id: int) -> MeetingRecording:
        rec = await self._uow.session.get(MeetingRecording, recording_id)
        if rec is None:
            raise NotFoundError("Recording not found.", code="crm.recording_not_found")
        return rec

    def file(self, rec: MeetingRecording) -> tuple[Path, str]:
        path = self._storage.resolve_path(rec.file_path)
        if not path.is_file():
            raise NotFoundError("The audio file is missing.", code="crm.recording_missing")
        return path, AUDIO_TYPES.get(path.suffix, "application/octet-stream")

    async def list_for(self, meeting_id: int) -> list[MeetingRecording]:
        stmt = (
            select(MeetingRecording)
            .where(MeetingRecording.meeting_id == meeting_id)
            .order_by(MeetingRecording.id.desc())
        )
        return list((await self._uow.session.execute(stmt)).scalars())

    async def queue_text(self, rec: MeetingRecording) -> None:
        if rec.status in ("stored", "failed"):
            rec.status, rec.error = "queued", ""
            await self._uow.commit()

    async def delete(self, rec: MeetingRecording) -> None:
        path = rec.file_path
        await self._uow.session.delete(rec)
        await self._uow.commit()
        await self._storage.delete(path)

    async def has_waiting(self) -> bool:
        stmt = select(MeetingRecording.id).where(_waiting()).limit(1)
        return (await self._uow.session.execute(stmt)).first() is not None

    async def transcribe_waiting(self, speech: SpeechToText) -> str:
        """Worker: turn queued recordings into transcripts, one at a time."""
        session = self._uow.session
        done = failed = 0
        while True:
            rec_id = (
                await session.execute(
                    select(MeetingRecording.id)
                    .where(_waiting())
                    .order_by(MeetingRecording.id)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if rec_id is None:
                return f"Transcribed {done} recording(s), {failed} failed."
            claimed = await session.execute(
                update(MeetingRecording)
                .where(MeetingRecording.id == rec_id, _waiting())
                .values(status="processing", started_at=datetime.now(UTC))
            )
            await self._uow.commit()  # never hold SQLite's write lock while listening
            if not claimed.rowcount:  # type: ignore[attr-defined]
                continue
            rec = await session.get(MeetingRecording, rec_id, populate_existing=True)
            if rec is None:
                continue
            meeting_id, error, result = rec.meeting_id, "", {"text": "", "language": ""}
            try:
                path, _ = self.file(rec)
                await self._uow.commit()
                result = await speech.transcribe_with_language(
                    path.read_bytes(), filename=path.name
                )
                if not result["text"].strip():
                    error = "No speech was heard in this recording."
            except Exception as exc:
                logger.exception("recording_transcription_failed", recording_id=rec_id)
                error = str(exc)[:500] or "Speech to text failed."
            text = result["text"].strip()
            still_there = await session.execute(
                update(MeetingRecording)
                .where(MeetingRecording.id == rec_id)
                .values(status="failed" if error else "done", error=error)
            )
            if text and not error and still_there.rowcount:  # type: ignore[attr-defined]
                session.add(
                    MeetingTranscript(
                        meeting_id=meeting_id,
                        source="recording",
                        raw_text=text,
                        segments_json=TranscriptParser().parse(text),
                        language=result.get("language") or "",
                    )
                )
            await self._uow.commit()
            done, failed = (done, failed + 1) if error else (done + 1, failed)
