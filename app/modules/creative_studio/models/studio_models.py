"""SQLAlchemy 2.0 ORM models for Creative Studio."""

from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.mixins import TimestampMixin


class MusicTrack(TimestampMixin, Base):
    __tablename__ = "studio_music_tracks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class StudioVoice(TimestampMixin, Base):
    __tablename__ = "studio_voices"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), default="edge-tts", nullable=False)
    voice_id: Mapped[str] = mapped_column(String(140), default="en-IN-NeerjaNeural", nullable=False)
    sample_wav_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class StudioSkill(TimestampMixin, Base):
    __tablename__ = "studio_skills"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(140), unique=True, nullable=False)
    markdown_body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class CreativeAsset(TimestampMixin, Base):
    __tablename__ = "studio_creative_assets"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(220), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="video", nullable=False)
    format: Mapped[str] = mapped_column(String(24), default="portrait", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)
    script_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    output_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    autopilot: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    review: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    feedback: Mapped[str] = mapped_column(Text, default="", nullable=False)
    music_id: Mapped[int | None] = mapped_column(
        ForeignKey("studio_music_tracks.id", ondelete="SET NULL"), nullable=True
    )
    voice_id: Mapped[int | None] = mapped_column(
        ForeignKey("studio_voices.id", ondelete="SET NULL"), nullable=True
    )


class ContentIdea(TimestampMixin, Base):
    __tablename__ = "studio_content_ideas"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    angle: Mapped[str] = mapped_column(Text, default="", nullable=False)
    origin: Mapped[str] = mapped_column(String(24), default="manual", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    sources_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("studio_creative_assets.id", ondelete="SET NULL"), nullable=True
    )
