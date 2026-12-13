"""add_livekit_voice_and_creative_studio_pipeline

Revision ID: e7a9c1f3d8b2
Revises: d91f4b2c7e1a
Create Date: 2026-12-13 15:05:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7a9c1f3d8b2"
down_revision: str | Sequence[str] | None = "d91f4b2c7e1a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # AI Config: Voice / STT / LiveKit / Research fields
    op.add_column("ai_configs", sa.Column("tts_voice_en", sa.String(length=64), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("tts_voice_hi", sa.String(length=64), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("tts_voice_gu", sa.String(length=64), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("stt_base_url", sa.String(length=255), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("stt_model", sa.String(length=100), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("stt_api_key_encrypted", sa.Text(), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("livekit_url", sa.String(length=255), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("livekit_public_url", sa.String(length=255), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("livekit_api_key", sa.String(length=128), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("livekit_api_secret_encrypted", sa.Text(), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("research_topics", sa.Text(), nullable=False, server_default=""))
    op.add_column("ai_configs", sa.Column("youtube_api_key_encrypted", sa.Text(), nullable=False, server_default=""))

    # AI Agent Profiles: Meeting voice, accent color, in_meeting toggle
    op.add_column("ai_agent_profiles", sa.Column("voice", sa.String(length=64), nullable=False, server_default=""))
    op.add_column("ai_agent_profiles", sa.Column("accent", sa.String(length=16), nullable=False, server_default=""))
    op.add_column("ai_agent_profiles", sa.Column("in_meeting", sa.Boolean(), nullable=False, server_default=sa.true()))

    # Creative Studio: MusicTrack, StudioVoice, StudioSkill
    with op.batch_alter_table("studio_music_tracks", schema=None) as batch_op:
        batch_op.add_column(sa.Column("created_by_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            batch_op.f("fk_studio_music_tracks_created_by_id_users"),
            "users",
            ["created_by_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("studio_voices", schema=None) as batch_op:
        batch_op.add_column(sa.Column("created_by_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            batch_op.f("fk_studio_voices_created_by_id_users"),
            "users",
            ["created_by_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("studio_skills", schema=None) as batch_op:
        batch_op.add_column(sa.Column("kind", sa.String(length=24), nullable=True))
        batch_op.add_column(sa.Column("updated_by_id", sa.Integer(), nullable=True))
        batch_op.create_unique_constraint(batch_op.f("uq_studio_skills_kind"), ["kind"])
        batch_op.create_foreign_key(
            batch_op.f("fk_studio_skills_updated_by_id_users"),
            "users",
            ["updated_by_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # Creative Studio: CreativeAsset pack/video/poster fields
    with op.batch_alter_table("studio_creative_assets", schema=None) as batch_op:
        batch_op.add_column(sa.Column("brief", sa.Text(), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("voice", sa.String(length=64), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("renderer", sa.String(length=24), nullable=False, server_default="both"))
        batch_op.add_column(sa.Column("make_long", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column("make_short", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column("make_images", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column("theme", sa.String(length=16), nullable=False, server_default="light"))
        batch_op.add_column(sa.Column("queued_for", sa.String(length=16), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("short_output_path", sa.String(length=500), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("images_output_path", sa.String(length=500), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("duration", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("error", sa.Text(), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("music", sa.String(length=32), nullable=False, server_default="auto"))
        batch_op.add_column(sa.Column("created_by_id", sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f("ix_studio_creative_assets_kind"), ["kind"], unique=False)
        batch_op.create_index(batch_op.f("ix_studio_creative_assets_status"), ["status"], unique=False)
        batch_op.create_index(batch_op.f("ix_studio_creative_assets_review"), ["review"], unique=False)
        batch_op.create_foreign_key(
            batch_op.f("fk_studio_creative_assets_created_by_id_users"),
            "users",
            ["created_by_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # Creative Studio: ContentIdea fields
    with op.batch_alter_table("studio_content_ideas", schema=None) as batch_op:
        batch_op.add_column(sa.Column("why", sa.Text(), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("kind", sa.String(length=24), nullable=False, server_default="video"))
        batch_op.add_column(sa.Column("format", sa.String(length=24), nullable=False, server_default="story"))
        batch_op.add_column(sa.Column("reviewed_by_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index(batch_op.f("ix_studio_content_ideas_status"), ["status"], unique=False)
        batch_op.create_foreign_key(
            batch_op.f("fk_studio_content_ideas_reviewed_by_id_users"),
            "users",
            ["reviewed_by_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # Creative Studio: AssetImage table
    op.create_table(
        "studio_asset_images",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("asset_id", sa.Integer(), nullable=False),
        sa.Column("slot", sa.String(length=40), nullable=False),
        sa.Column("file_path", sa.String(length=500), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["studio_creative_assets.id"],
            name=op.f("fk_studio_asset_images_asset_id_studio_creative_assets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_studio_asset_images")),
        sa.UniqueConstraint("asset_id", "slot", name="uq_studio_asset_image_slot"),
    )
    with op.batch_alter_table("studio_asset_images", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_studio_asset_images_asset_id"), ["asset_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("studio_asset_images", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_studio_asset_images_asset_id"))
    op.drop_table("studio_asset_images")

    with op.batch_alter_table("studio_content_ideas", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_studio_content_ideas_reviewed_by_id_users"), type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_studio_content_ideas_status"))
        batch_op.drop_column("reviewed_at")
        batch_op.drop_column("reviewed_by_id")
        batch_op.drop_column("format")
        batch_op.drop_column("kind")
        batch_op.drop_column("why")

    with op.batch_alter_table("studio_creative_assets", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_studio_creative_assets_created_by_id_users"), type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_studio_creative_assets_review"))
        batch_op.drop_index(batch_op.f("ix_studio_creative_assets_status"))
        batch_op.drop_index(batch_op.f("ix_studio_creative_assets_kind"))
        batch_op.drop_column("created_by_id")
        batch_op.drop_column("music")
        batch_op.drop_column("error")
        batch_op.drop_column("duration")
        batch_op.drop_column("images_output_path")
        batch_op.drop_column("short_output_path")
        batch_op.drop_column("queued_for")
        batch_op.drop_column("theme")
        batch_op.drop_column("make_images")
        batch_op.drop_column("make_short")
        batch_op.drop_column("make_long")
        batch_op.drop_column("renderer")
        batch_op.drop_column("voice")
        batch_op.drop_column("brief")

    with op.batch_alter_table("studio_skills", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_studio_skills_updated_by_id_users"), type_="foreignkey")
        batch_op.drop_constraint(batch_op.f("uq_studio_skills_kind"), type_="unique")
        batch_op.drop_column("updated_by_id")
        batch_op.drop_column("kind")

    with op.batch_alter_table("studio_voices", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_studio_voices_created_by_id_users"), type_="foreignkey")
        batch_op.drop_column("created_by_id")

    with op.batch_alter_table("studio_music_tracks", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_studio_music_tracks_created_by_id_users"), type_="foreignkey")
        batch_op.drop_column("created_by_id")

    op.drop_column("ai_agent_profiles", "in_meeting")
    op.drop_column("ai_agent_profiles", "accent")
    op.drop_column("ai_agent_profiles", "voice")

    op.drop_column("ai_configs", "youtube_api_key_encrypted")
    op.drop_column("ai_configs", "research_topics")
    op.drop_column("ai_configs", "livekit_api_secret_encrypted")
    op.drop_column("ai_configs", "livekit_api_key")
    op.drop_column("ai_configs", "livekit_public_url")
    op.drop_column("ai_configs", "livekit_url")
    op.drop_column("ai_configs", "stt_api_key_encrypted")
    op.drop_column("ai_configs", "stt_model")
    op.drop_column("ai_configs", "stt_base_url")
    op.drop_column("ai_configs", "tts_voice_gu")
    op.drop_column("ai_configs", "tts_voice_hi")
    op.drop_column("ai_configs", "tts_voice_en")
