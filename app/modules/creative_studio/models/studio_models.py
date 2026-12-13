"""SQLAlchemy 2.0 ORM models for Creative Studio (content, ideas, voices, music, skills)."""

from datetime import datetime
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.mixins import TimestampMixin


class MusicTrack(TimestampMixin, Base):
    """Background music track for rendered Creative Studio videos."""

    __tablename__ = "studio_music_tracks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class StudioVoice(TimestampMixin, Base):
    """Cloned Chatterbox or Edge TTS voice profile for Creative Studio narrations."""

    __tablename__ = "studio_voices"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), default="chatterbox", nullable=False)
    voice_id: Mapped[str] = mapped_column(String(140), default="en-IN-NeerjaNeural", nullable=False)
    sample_wav_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class StudioSkill(TimestampMixin, Base):
    """Editable markdown playbook guiding LLM script generation per content kind."""

    __tablename__ = "studio_skills"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(140), unique=True, nullable=False)
    kind: Mapped[str | None] = mapped_column(String(24), unique=True, nullable=True)
    markdown_body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class CreativeAsset(TimestampMixin, Base):
    """Content piece: brief -> AI script -> rendered video/pack/poster -> review."""

    __tablename__ = "studio_creative_assets"

    SIZES: ClassVar[dict[str, tuple[int, int]]] = {
        "story": (1080, 1920),
        "portrait": (1080, 1350),
        "square": (1080, 1080),
        "landscape": (1920, 1080),
        "1080x1920": (1080, 1920),
        "1920x1080": (1920, 1080),
        "1080x1080": (1080, 1080),
    }

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(220), nullable=False)
    brief: Mapped[str] = mapped_column(Text, default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="video", nullable=False, index=True)
    format: Mapped[str] = mapped_column(String(24), default="portrait", nullable=False)
    voice: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    renderer: Mapped[str] = mapped_column(String(24), default="both", nullable=False)
    make_long: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    make_short: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    make_images: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    theme: Mapped[str] = mapped_column(String(16), default="light", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False, index=True)
    queued_for: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    script_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    output_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    short_output_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    images_output_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    autopilot: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    review: Mapped[str] = mapped_column(String(24), default="", nullable=False, index=True)
    feedback: Mapped[str] = mapped_column(Text, default="", nullable=False)
    music: Mapped[str] = mapped_column(String(32), default="auto", nullable=False)
    music_id: Mapped[int | None] = mapped_column(
        ForeignKey("studio_music_tracks.id", ondelete="SET NULL"), nullable=True
    )
    voice_id: Mapped[int | None] = mapped_column(
        ForeignKey("studio_voices.id", ondelete="SET NULL"), nullable=True
    )
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    @property
    def is_pack(self) -> bool:
        """Return True when this asset is a multi-part content pack."""
        return self.kind == "pack"

    @property
    def parts(self) -> list[str]:
        """Return enabled output parts for a content pack."""
        if not self.is_pack:
            return []
        enabled: list[str] = []
        if self.make_long:
            enabled.append("long")
        if self.make_short:
            enabled.append("short")
        if self.make_images:
            enabled.append("images")
        return enabled

    @property
    def busy(self) -> bool:
        """Return True while scripting or rendering is queued or running."""
        return self.status in ("queued", "scripting", "rendering")

    @property
    def has_output(self) -> bool:
        """Return True if at least one rendered file path is stored."""
        return bool(self.output_path or self.short_output_path or self.images_output_path)

    @property
    def slide_count(self) -> int:
        """Return number of slides generated for pack carousel or image asset."""
        if self.is_pack:
            return int(self.script_json.get("slides_made") or 0)
        return len(self.script_json.get("slides") or [])

    @property
    def stage(self) -> str:
        """Return pipeline stage label matching the Django Creative Studio UI."""
        if self.status == "failed":
            return "failed"
        if (self.status == "queued" and self.queued_for == "script") or self.status == "scripting":
            return "script"
        if self.status in ("queued", "rendering"):
            return "render"
        if self.review == "pending":
            return "review"
        return "done" if self.status == "done" else "edit"


class AssetImage(TimestampMixin, Base):
    """Picture uploaded for a specific slot of a CreativeAsset (logo, photo, scene-2, beat-1)."""

    __tablename__ = "studio_asset_images"
    __table_args__ = (UniqueConstraint("asset_id", "slot", name="uq_studio_asset_image_slot"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    asset_id: Mapped[int] = mapped_column(
        ForeignKey("studio_creative_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    slot: Mapped[str] = mapped_column(String(40), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)


class ContentIdea(TimestampMixin, Base):
    """Research idea from news, YouTube, or manual entry; approving queues an asset."""

    __tablename__ = "studio_content_ideas"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    angle: Mapped[str] = mapped_column(Text, default="", nullable=False)
    why: Mapped[str] = mapped_column(Text, default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="video", nullable=False)
    format: Mapped[str] = mapped_column(String(24), default="story", nullable=False)
    origin: Mapped[str] = mapped_column(String(24), default="manual", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    sources_json: Mapped[list[str] | list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("studio_creative_assets.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
