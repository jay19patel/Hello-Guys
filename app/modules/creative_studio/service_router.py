"""Creative Studio service & REST router (ideas, scripts, packs, videos, posters, studio ops)."""

from __future__ import annotations

import asyncio
import mimetypes
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, update

from app.core.config import get_settings
from app.core.dependencies import UnitOfWorkDep
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.modules.auth_identity.dependencies import (
    AdminPrincipalDep,
    CurrentPrincipalDep,
    StaffPrincipalDep,
)
from app.modules.creative_studio import narrator
from app.modules.creative_studio.media import (
    check_image_bytes,
    check_music_bytes,
    delete_media_file,
    image_slots,
    resolve_media_path,
    save_media_bytes,
    voice_sample_bytes,
)
from app.modules.creative_studio.models.studio_models import (
    AssetImage,
    ContentIdea,
    CreativeAsset,
    MusicTrack,
    StudioSkill,
    StudioVoice,
)
from app.modules.creative_studio.pipeline import (
    enqueue_studio_job,
    make_background_task,
    run_render_pipeline,
    run_research_pipeline,
    run_script_pipeline,
)
from app.modules.creative_studio.render import (
    extract_video_thumbnail,
    slides_from_output,
)
from app.modules.creative_studio.research import resolve_research_topics
from app.modules.creative_studio.script import builtin_skill, clean_script, normalized
from app.modules.hello_guy_ai.models.ai_models import AIConfig
from app.modules.hello_guy_ai.services.ai_mode import ensure_ai_enabled, is_ai_enabled
from app.modules.hello_guy_ai.services.voice_service import VOICE_CHOICES

KIND_LABELS: dict[str, str] = {
    "pack": "Content pack",
    "video": "Short video",
    "product": "SaaS product video",
    "image": "Image",
    "pdf": "Document",
}
FORMAT_LABELS: dict[str, str] = {
    "story": "Vertical 9:16 (Reels, Shorts, Stories)",
    "portrait": "Portrait 4:5 (posters, carousels)",
    "square": "Square 1:1 (feed post)",
    "landscape": "Landscape 16:9 (YouTube, LinkedIn)",
    "1080x1920": "1080x1920 (Reel / Vertical)",
    "1920x1080": "1920x1080 (YouTube / Slide)",
    "1080x1080": "1080x1080 (Square Post)",
    "a4": "A4 Brochure",
}
RENDERER_LABELS: dict[str, str] = {
    "both": "HyperFrames + Remotion (Best)",
    "hyperframes": "HyperFrames (HTML + GSAP)",
    "remotion": "Remotion (React Kinetic)",
}
THEME_LABELS: dict[str, str] = {
    "light": "Light: airy gradient, white cards, serif accents",
    "dark": "Dark: black tech explainer, blue accents",
}
STALL_AFTER = timedelta(minutes=5)


class CreativeStudioService:
    """Manages content ideas, assets, scripts, media slots, voices, music, skills, and rendering."""

    def __init__(self, uow: UnitOfWorkDep) -> None:
        self._uow = uow
        self._session = uow.session

    async def voice_choices(self) -> dict[str, Any]:
        """Return grouped cloned (Chatterbox) and Edge neural voice choices."""
        voices = await self.list_voices()
        own = [
            (f"clone:{v.id}", f"{v.name}{' (default)' if v.is_default else ''}")
            for v in voices
        ]
        groups: list[tuple[str, list[tuple[str, str]]]] = [
            ("Microsoft Edge (Recommended)", list(VOICE_CHOICES))
        ]
        if own:
            groups.insert(
                0,
                ("My voices · Chatterbox", [*own, ("chatterbox", "Chatterbox's own voice")]),
            )
        else:
            groups.append(("Chatterbox", [("chatterbox", "Chatterbox's own voice")]))
        default_name = next((name for _, name in own if name.endswith("(default)")), "")
        return {
            "groups": groups,
            "values": {v for _, opts in groups for v, _ in opts} | {""},
            "auto": (
                f"{default_name.removesuffix(' (default)')} (your default voice)"
                if default_name
                else "Andrew · warm natural narrator (auto by language)"
            ),
        }

    # ---- Ideas & Research ---------------------------------------------------

    async def create_idea(
        self,
        *,
        title: str,
        angle: str = "",
        why: str = "",
        kind: str = "video",
        fmt: str = "story",
        origin: str = "manual",
        sources: list[Any] | None = None,
    ) -> ContentIdea:
        idea = ContentIdea(
            title=title.strip()[:240],
            angle=angle.strip(),
            why=why.strip(),
            kind=kind,
            format=fmt,
            origin=origin,
            sources_json=sources or [],
        )
        self._session.add(idea)
        await self._uow.commit()
        return idea

    async def list_ideas(self, *, status_filter: str = "") -> list[ContentIdea]:
        stmt = select(ContentIdea).order_by(ContentIdea.created_at.desc())
        if status_filter in ("pending", "approved", "rejected"):
            stmt = stmt.where(ContentIdea.status == status_filter)
        return list((await self._session.execute(stmt)).scalars().all())

    async def approve_idea_to_asset(
        self,
        *,
        idea_id: int,
        kind: str = "",
        fmt: str = "",
        title: str = "",
        angle: str = "",
        actor_id: int | None = None,
        queue_script_job: bool = False,
        request: Request | None = None,
    ) -> CreativeAsset:
        idea = await self._session.get(ContentIdea, idea_id)
        if idea is None:
            raise NotFoundError(f"ContentIdea {idea_id} not found.", code="studio.idea_not_found")
        if idea.asset_id is not None:
            raise ConflictError(
                f"ContentIdea {idea_id} already has asset {idea.asset_id}.",
                code="studio.idea_already_approved",
            )
        chosen_kind = kind or idea.kind or "video"
        chosen_fmt = (
            "landscape"
            if chosen_kind == "pack"
            else (fmt or idea.format or ("portrait" if chosen_kind == "image" else "story"))
        )
        chosen_title = (title or idea.title).strip()[:220]
        chosen_angle = (angle or idea.angle).strip()

        idea.status = "approved"
        idea.reviewed_by_id = actor_id
        idea.reviewed_at = datetime.now(UTC)
        if queue_script_job and not await is_ai_enabled(self._session):
            queue_script_job = False

        asset = CreativeAsset(
            title=chosen_title,
            brief=chosen_angle,
            kind=chosen_kind,
            format=chosen_fmt,
            status="queued" if queue_script_job else "draft",
            queued_for="script" if queue_script_job else "",
            autopilot=queue_script_job,
            script_json={"hook": chosen_title, "angle": chosen_angle, "scenes": []},
            created_by_id=actor_id,
        )
        self._session.add(asset)
        await self._session.flush()
        idea.asset_id = asset.id
        await self._uow.commit()

        if queue_script_job:
            await self.dispatch_script(asset.id, request=request)
        return asset

    async def reject_idea(self, *, idea_id: int, actor_id: int | None = None) -> ContentIdea:
        idea = await self._session.get(ContentIdea, idea_id)
        if idea is None:
            raise NotFoundError(f"ContentIdea {idea_id} not found.", code="studio.idea_not_found")
        if idea.status == "pending":
            idea.status = "rejected"
            idea.reviewed_by_id = actor_id
            idea.reviewed_at = datetime.now(UTC)
            await self._uow.commit()
        return idea

    async def trigger_research(
        self, *, origin: str = "manual", request: Request | None = None
    ) -> str:
        """Enqueue trend research on arq or run in background."""
        await ensure_ai_enabled(self._session)
        if await enqueue_studio_job("studio_research_task", origin):
            return "queued"
        if request is not None and hasattr(request.app.state, "session_factory"):
            make_background_task(
                request.app.state.session_factory,
                getattr(request.app.state, "realtime_hub", None),
                run_research_pipeline,
                origin=origin,
            )
            return "started"
        return "skipped"

    async def research_topics(self, ai_cfg: AIConfig) -> list[str]:
        """Return effective Creative Studio research keywords."""
        return await resolve_research_topics(self._session, ai_cfg)

    # ---- Assets, Scripts, Production & Rendering ----------------------------

    async def create_asset(
        self,
        *,
        title: str,
        kind: str = "video",
        fmt: str = "portrait",
        brief: str = "",
        script: dict[str, Any] | None = None,
        voice: str = "",
        renderer: str = "both",
        theme: str = "light",
        make_long: bool = True,
        make_short: bool = True,
        make_images: bool = True,
        created_by_id: int | None = None,
        auto_script: bool = False,
        request: Request | None = None,
    ) -> CreativeAsset:
        if kind == "pack" and not (make_long or make_short or make_images):
            raise ValidationError(
                "Switch on at least one part: long video, short or images.",
                code="studio.empty_pack",
            )
        resolved_fmt = "landscape" if kind == "pack" else fmt
        resolved_brief = brief.strip() or (
            str((script or {}).get("hook") or "").strip() if script else ""
        )
        if auto_script and not await is_ai_enabled(self._session):
            auto_script = False
        asset = CreativeAsset(
            title=title.strip()[:220],
            brief=resolved_brief,
            kind=kind,
            format=resolved_fmt,
            voice=voice,
            renderer=renderer if renderer in ("both", "hyperframes", "remotion") else "both",
            theme=theme if theme in ("light", "dark") else "light",
            make_long=make_long,
            make_short=make_short,
            make_images=make_images,
            status="queued" if auto_script else "draft",
            queued_for="script" if auto_script else "",
            script_json=script or {"hook": title.strip(), "scenes": []},
            created_by_id=created_by_id,
        )
        self._session.add(asset)
        await self._uow.commit()
        if auto_script:
            await self.dispatch_script(asset.id, request=request)
        return asset

    async def get_asset(self, asset_id: int) -> CreativeAsset:
        asset = await self._session.get(CreativeAsset, asset_id)
        if asset is None:
            raise NotFoundError(
                f"CreativeAsset {asset_id} not found.", code="studio.asset_not_found"
            )
        return asset

    async def list_assets(
        self, *, kind: str = "", review: str = "", query: str = ""
    ) -> list[CreativeAsset]:
        stmt = select(CreativeAsset).order_by(CreativeAsset.created_at.desc())
        if kind in ("pack", "video", "product", "image", "pdf"):
            stmt = stmt.where(CreativeAsset.kind == kind)
        if query.strip():
            stmt = stmt.where(CreativeAsset.title.ilike(f"%{query.strip()}%"))
        if review == "pending":
            stmt = stmt.where(CreativeAsset.review == "pending")
        elif review == "approved":
            stmt = stmt.where(
                or_(
                    CreativeAsset.review == "approved",
                    (CreativeAsset.review == "") & (CreativeAsset.status == "done"),
                )
            )
        return list((await self._session.execute(stmt)).scalars().all())

    async def kind_counts(self, *, review: str = "") -> tuple[dict[str, int], int]:
        stmt = select(CreativeAsset.kind, func.count(CreativeAsset.id)).group_by(
            CreativeAsset.kind
        )
        if review == "pending":
            stmt = stmt.where(CreativeAsset.review == "pending")
        elif review == "approved":
            stmt = stmt.where(
                or_(
                    CreativeAsset.review == "approved",
                    (CreativeAsset.review == "") & (CreativeAsset.status == "done"),
                )
            )
        counts = {str(k): int(v) for k, v in (await self._session.execute(stmt)).all()}
        return counts, sum(counts.values())

    async def production_context(self) -> dict[str, Any]:
        """Return currently queued/running/recent assets for the In-Production strip."""
        now = datetime.now(UTC)
        recent_done = now - timedelta(minutes=15)
        recent_fail = now - timedelta(hours=24)
        stmt = (
            select(CreativeAsset)
            .where(
                or_(
                    CreativeAsset.status.in_(("queued", "scripting", "rendering")),
                    (CreativeAsset.status == "draft")
                    & (CreativeAsset.autopilot.is_(True))
                    & (CreativeAsset.kind == "product"),
                    (CreativeAsset.status == "done")
                    & (CreativeAsset.autopilot.is_(True))
                    & (CreativeAsset.updated_at >= recent_done),
                    (CreativeAsset.status == "failed")
                    & (CreativeAsset.updated_at >= recent_fail),
                )
            )
            .order_by(CreativeAsset.updated_at.asc())
            .limit(12)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        queued = [a for a in rows if a.status == "queued"]
        working = any(a.status in ("scripting", "rendering") for a in rows)
        order = {"script": 0, "render": 0, "edit": 1, "review": 1, "done": 1, "failed": 2}
        rows.sort(key=lambda a: order.get(a.stage, 3))
        stalled = False
        if queued and not working and queued[0].updated_at:
            upd = queued[0].updated_at
            if upd.tzinfo is None:
                upd = upd.replace(tzinfo=UTC)
            stalled = (now - upd) > STALL_AFTER
        return {
            "production": rows,
            "production_busy": bool(queued) or working,
            "production_stalled": stalled,
        }

    async def update_asset_script(
        self,
        *,
        asset_id: int,
        script_data: dict[str, Any],
        voice: str | None = None,
        renderer: str | None = None,
        music: str | None = None,
        theme: str | None = None,
        make_long: bool | None = None,
        make_short: bool | None = None,
        make_images: bool | None = None,
    ) -> CreativeAsset:
        asset = await self.get_asset(asset_id)
        if asset.busy:
            raise ConflictError(
                "Asset is still processing; wait until it finishes.", code="studio.asset_busy"
            )
        try:
            cleaned = clean_script(asset.kind, script_data)
        except ValueError as exc:
            raise ValidationError(str(exc), code="studio.invalid_script") from exc

        if asset.is_pack:
            nl = asset.make_long if make_long is None else make_long
            ns = asset.make_short if make_short is None else make_short
            ni = asset.make_images if make_images is None else make_images
            if not (nl or ns or ni):
                raise ValidationError(
                    "Switch on at least one part: long video, short or images.",
                    code="studio.empty_pack",
                )
            asset.make_long, asset.make_short, asset.make_images = nl, ns, ni
            if theme in ("light", "dark"):
                asset.theme = theme

        asset.script_json = cleaned
        if voice is not None:
            vc = await self.voice_choices()
            if voice in vc["values"]:
                asset.voice = voice
        if renderer in ("both", "hyperframes", "remotion"):
            asset.renderer = renderer
        if music is not None:
            asset.music = music
        asset.status = "draft"
        asset.error = ""
        await self._uow.commit()
        return asset

    async def dispatch_script(self, asset_id: int, *, request: Request | None = None) -> None:
        await ensure_ai_enabled(self._session)
        if await enqueue_studio_job("studio_script_task", asset_id):
            return
        if request is not None and hasattr(request.app.state, "session_factory"):
            make_background_task(
                request.app.state.session_factory,
                getattr(request.app.state, "realtime_hub", None),
                run_script_pipeline,
                asset_id=asset_id,
            )

    async def dispatch_render(self, asset_id: int, *, request: Request | None = None) -> None:
        if await enqueue_studio_job("studio_render_task", asset_id):
            return
        if request is not None and hasattr(request.app.state, "session_factory"):
            make_background_task(
                request.app.state.session_factory,
                getattr(request.app.state, "realtime_hub", None),
                run_render_pipeline,
                asset_id=asset_id,
            )

    async def queue_script(
        self, asset_id: int, *, request: Request | None = None
    ) -> CreativeAsset:
        asset = await self.get_asset(asset_id)
        if asset.busy:
            raise ConflictError("Asset is already queued or running.", code="studio.asset_busy")
        asset.status = "queued"
        asset.queued_for = "script"
        asset.error = ""
        await self._uow.commit()
        await self.dispatch_script(asset.id, request=request)
        return asset

    async def queue_render(
        self, asset_id: int, *, request: Request | None = None
    ) -> CreativeAsset:
        asset = await self.get_asset(asset_id)
        if asset.busy:
            raise ConflictError("Asset is already queued or running.", code="studio.asset_busy")
        if not asset.script_json:
            raise ValidationError("Write the script first.", code="studio.missing_script")
        asset.status = "queued"
        asset.queued_for = "render"
        asset.error = ""
        await self._uow.commit()
        await self.dispatch_render(asset.id, request=request)
        return asset

    async def queue_again(
        self, asset_id: int, *, request: Request | None = None
    ) -> CreativeAsset:
        asset = await self.get_asset(asset_id)
        asset.status = "queued"
        asset.error = ""
        if asset.queued_for == "render" or (asset.script_json and asset.queued_for != "script"):
            asset.queued_for = "render"
            await self._uow.commit()
            await self.dispatch_render(asset.id, request=request)
        else:
            asset.queued_for = "script"
            await self._uow.commit()
            await self.dispatch_script(asset.id, request=request)
        return asset

    async def review_asset(
        self,
        *,
        asset_id: int,
        decision: str,
        feedback: str = "",
        requeue_rework: bool = False,
        request: Request | None = None,
    ) -> CreativeAsset:
        asset = await self.get_asset(asset_id)
        asset.review = decision
        asset.feedback = feedback.strip()[:2000]
        if decision == "approved":
            asset.status = "done"
        elif decision == "rework":
            if requeue_rework:
                if not asset.feedback:
                    raise ValidationError(
                        "Say what should change.", code="studio.feedback_required"
                    )
                asset.autopilot = True
                asset.status = "queued"
                asset.queued_for = "script"
                await self._uow.commit()
                await self.dispatch_script(asset.id, request=request)
                return asset
            asset.status = "draft"
        await self._uow.commit()
        return asset

    async def delete_asset(self, asset_id: int, *, actor: AuthenticatedPrincipal) -> None:
        asset = await self.get_asset(asset_id)
        if actor.role != UserRole.ADMIN and asset.created_by_id not in (None, actor.user_id):
            raise ForbiddenError("Only the creator or an Admin can delete this.")
        images = await self.list_asset_images(asset_id)
        for img in images:
            delete_media_file(img.file_path)
        for rel in (asset.output_path, asset.short_output_path, asset.images_output_path):
            delete_media_file(rel)
        await self._session.delete(asset)
        await self._uow.commit()

    # ---- Asset Image Slots --------------------------------------------------

    async def list_asset_images(self, asset_id: int) -> list[AssetImage]:
        stmt = select(AssetImage).where(AssetImage.asset_id == asset_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def upload_asset_image(
        self, *, asset_id: int, slot: str, data: bytes
    ) -> AssetImage:
        asset = await self.get_asset(asset_id)
        allowed_slots = {s["slot"] for s in image_slots(asset)}
        if slot not in allowed_slots:
            raise ValidationError(
                "Pick a picture for one of the listed slots.", code="studio.invalid_slot"
            )
        try:
            ext = check_image_bytes(data)
        except ValueError as exc:
            raise ValidationError(str(exc), code="studio.invalid_image") from exc

        stmt = select(AssetImage).where(AssetImage.asset_id == asset_id, AssetImage.slot == slot)
        old = (await self._session.execute(stmt)).scalar_one_or_none()
        if old is not None:
            delete_media_file(old.file_path)
            await self._session.delete(old)
            await self._session.flush()

        rel = save_media_bytes(f"creative_studio/uploads/{asset_id}-{slot}.{ext}", data)
        img = AssetImage(asset_id=asset_id, slot=slot, file_path=rel)
        self._session.add(img)
        await self._uow.commit()
        return img

    async def remove_asset_image(self, *, asset_id: int, slot: str) -> None:
        stmt = select(AssetImage).where(AssetImage.asset_id == asset_id, AssetImage.slot == slot)
        old = (await self._session.execute(stmt)).scalar_one_or_none()
        if old is not None:
            delete_media_file(old.file_path)
            await self._session.delete(old)
            await self._uow.commit()

    # ---- Voices & Music -----------------------------------------------------

    async def list_voices(self) -> list[StudioVoice]:
        stmt = select(StudioVoice).order_by(StudioVoice.is_default.desc(), StudioVoice.name.asc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def add_voice(
        self,
        *,
        name: str,
        provider: str = "edge-tts",
        voice_id: str = "en-IN-NeerjaNeural",
        sample_wav_path: str = "",
        is_default: bool = False,
        created_by_id: int | None = None,
    ) -> StudioVoice:
        if is_default:
            await self._session.execute(update(StudioVoice).values(is_default=False))
        v = StudioVoice(
            name=name.strip() or "My voice",
            provider=provider,
            voice_id=voice_id,
            sample_wav_path=sample_wav_path,
            is_default=is_default,
            created_by_id=created_by_id,
        )
        self._session.add(v)
        await self._uow.commit()
        return v

    async def upload_voice_sample(
        self,
        *,
        name: str,
        data: bytes,
        filename: str,
        is_default: bool = False,
        created_by_id: int | None = None,
    ) -> StudioVoice:
        try:
            wav = await asyncio.to_thread(voice_sample_bytes, data, filename)
        except ValueError as exc:
            raise ValidationError(str(exc), code="studio.invalid_voice_sample") from exc
        existing = await self.list_voices()
        make_default = is_default or not existing
        rel = save_media_bytes(
            f"creative_studio/voices/{len(existing) + 1}-{abs(hash(name)) % 100000}.wav",
            wav,
        )
        return await self.add_voice(
            name=name,
            provider="chatterbox",
            voice_id="clone",
            sample_wav_path=rel,
            is_default=make_default,
            created_by_id=created_by_id,
        )

    async def set_default_voice(self, voice_id: int) -> StudioVoice:
        v = await self._session.get(StudioVoice, voice_id)
        if v is None:
            raise NotFoundError(f"Voice {voice_id} not found.", code="studio.voice_not_found")
        await self._session.execute(update(StudioVoice).values(is_default=False))
        v.is_default = True
        await self._uow.commit()
        return v

    async def delete_voice(self, voice_id: int) -> None:
        v = await self._session.get(StudioVoice, voice_id)
        if v is None:
            raise NotFoundError(f"Voice {voice_id} not found.", code="studio.voice_not_found")
        await self._session.execute(
            update(CreativeAsset)
            .where(CreativeAsset.voice == f"clone:{voice_id}")
            .values(voice="")
        )
        delete_media_file(v.sample_wav_path)
        await self._session.delete(v)
        await self._uow.commit()

    async def get_voice(self, voice_id: int) -> StudioVoice:
        v = await self._session.get(StudioVoice, voice_id)
        if v is None:
            raise NotFoundError(f"Voice {voice_id} not found.", code="studio.voice_not_found")
        return v

    async def list_music(self) -> list[MusicTrack]:
        stmt = select(MusicTrack).order_by(MusicTrack.is_default.desc(), MusicTrack.name.asc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def add_music(
        self,
        *,
        name: str,
        file_path: str,
        is_default: bool = False,
        created_by_id: int | None = None,
    ) -> MusicTrack:
        if is_default:
            await self._session.execute(update(MusicTrack).values(is_default=False))
        m = MusicTrack(
            name=name.strip() or "Track",
            file_path=file_path,
            is_default=is_default,
            created_by_id=created_by_id,
        )
        self._session.add(m)
        await self._uow.commit()
        return m

    async def upload_music_track(
        self,
        *,
        name: str,
        data: bytes,
        filename: str,
        is_default: bool = False,
        created_by_id: int | None = None,
    ) -> MusicTrack:
        try:
            await asyncio.to_thread(check_music_bytes, data, filename)
        except ValueError as exc:
            raise ValidationError(str(exc), code="studio.invalid_music") from exc
        existing = await self.list_music()
        ext = Path(filename or "track.mp3").suffix.lower() or ".mp3"
        rel = save_media_bytes(
            f"creative_studio/music/{len(existing) + 1}-{abs(hash(name)) % 100000}{ext}",
            data,
        )
        return await self.add_music(
            name=name,
            file_path=rel,
            is_default=is_default or not existing,
            created_by_id=created_by_id,
        )

    async def set_default_music(self, track_id: int) -> MusicTrack:
        m = await self._session.get(MusicTrack, track_id)
        if m is None:
            raise NotFoundError(f"Music track {track_id} not found.", code="studio.music_not_found")
        await self._session.execute(update(MusicTrack).values(is_default=False))
        m.is_default = True
        await self._uow.commit()
        return m

    async def delete_music(self, track_id: int) -> None:
        m = await self._session.get(MusicTrack, track_id)
        if m is None:
            raise NotFoundError(f"Music track {track_id} not found.", code="studio.music_not_found")
        delete_media_file(m.file_path)
        await self._session.delete(m)
        await self._uow.commit()

    async def get_music(self, track_id: int) -> MusicTrack:
        m = await self._session.get(MusicTrack, track_id)
        if m is None:
            raise NotFoundError(f"Music track {track_id} not found.", code="studio.music_not_found")
        return m

    # ---- Skills -------------------------------------------------------------

    async def upsert_skill(
        self,
        *,
        name: str,
        markdown_body: str,
        kind: str | None = None,
        updated_by_id: int | None = None,
    ) -> StudioSkill:
        clean_name = name.strip()
        existing = None
        if kind:
            existing = (
                await self._session.execute(select(StudioSkill).where(StudioSkill.kind == kind))
            ).scalar_one_or_none()
        if existing is None:
            existing = (
                await self._session.execute(
                    select(StudioSkill).where(StudioSkill.name == clean_name)
                )
            ).scalar_one_or_none()
        if existing is not None:
            existing.markdown_body = markdown_body
            if kind:
                existing.kind = kind
            existing.updated_by_id = updated_by_id
            await self._uow.commit()
            return existing
        skill = StudioSkill(
            name=clean_name,
            kind=kind,
            markdown_body=markdown_body,
            updated_by_id=updated_by_id,
        )
        self._session.add(skill)
        await self._uow.commit()
        return skill

    async def reset_skill(self, kind: str) -> None:
        existing = (
            await self._session.execute(select(StudioSkill).where(StudioSkill.kind == kind))
        ).scalar_one_or_none()
        if existing is not None:
            await self._session.delete(existing)
            await self._uow.commit()

    async def list_skills(self) -> list[StudioSkill]:
        return list((await self._session.execute(select(StudioSkill))).scalars().all())

    async def list_skills_catalog(self) -> list[dict[str, Any]]:
        """Return all 4 built-in Creative Studio skills merged with DB edits."""
        saved = await self.list_skills()
        by_kind = {s.kind or s.name: s for s in saved}
        out: list[dict[str, Any]] = []
        for kind in ("pack", "video", "product", "image"):
            row = by_kind.get(kind)
            out.append(
                {
                    "kind": kind,
                    "label": KIND_LABELS[kind],
                    "edited": row is not None,
                    "content": row.markdown_body if row else builtin_skill(kind),
                    "updated_at": row.updated_at if row else None,
                }
            )
        return out


def get_studio_service(uow: UnitOfWorkDep) -> CreativeStudioService:
    return CreativeStudioService(uow)


StudioDep = Annotated[CreativeStudioService, Depends(get_studio_service)]


class IdeaCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=240)
    angle: str = ""
    why: str = ""
    kind: str = "video"
    format: str = "story"
    sources: list[Any] = Field(default_factory=list)


class IdeaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    angle: str
    why: str = ""
    kind: str = "video"
    format: str = "story"
    origin: str
    status: str
    sources_json: list[Any] = Field(default_factory=list)
    asset_id: int | None
    created_at: datetime


AssetKind = Literal["pack", "video", "product", "image", "pdf"]
AssetFormat = Literal[
    "story", "portrait", "square", "landscape", "a4", "1080x1920", "1920x1080", "1080x1080"
]


class AssetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=220)
    kind: AssetKind = "video"
    format: AssetFormat = "portrait"
    brief: str = ""
    voice: str = ""
    renderer: Literal["both", "hyperframes", "remotion"] = "both"
    theme: Literal["light", "dark"] = "light"
    make_long: bool = True
    make_short: bool = True
    make_images: bool = True
    auto_script: bool = False
    script: dict[str, Any] = Field(default_factory=dict)


class AssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    brief: str = ""
    kind: str
    format: str
    voice: str = ""
    renderer: str = "both"
    theme: str = "light"
    make_long: bool = True
    make_short: bool = True
    make_images: bool = True
    status: str
    queued_for: str = ""
    script_json: dict[str, Any]
    output_path: str = ""
    short_output_path: str = ""
    images_output_path: str = ""
    duration: float | None = None
    error: str = ""
    review: str
    feedback: str
    music: str = "auto"
    created_at: datetime


class AssetScriptSaveRequest(BaseModel):
    script: dict[str, Any]
    voice: str | None = None
    renderer: Literal["both", "hyperframes", "remotion"] | None = None
    music: str | None = None
    theme: Literal["light", "dark"] | None = None
    make_long: bool | None = None
    make_short: bool | None = None
    make_images: bool | None = None


class AssetReviewRequest(BaseModel):
    decision: Literal["approved", "rework"]
    feedback: str = ""
    requeue_rework: bool = False


class SkillUpsert(BaseModel):
    name: str = Field(min_length=1, max_length=140)
    kind: str | None = None
    markdown_body: str


class SkillRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    kind: str | None = None
    markdown_body: str
    is_active: bool


class VoiceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    provider: str
    voice_id: str
    is_default: bool
    created_at: datetime


class MusicRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    file_path: str
    is_default: bool
    created_at: datetime


router = APIRouter(prefix="/studio", tags=["Creative Studio"])


@router.get("/ideas", response_model=list[IdeaRead])
async def list_ideas(
    _p: CurrentPrincipalDep, svc: StudioDep, status_filter: str = ""
) -> list[IdeaRead]:
    return [IdeaRead.model_validate(i) for i in await svc.list_ideas(status_filter=status_filter)]


@router.post("/ideas", response_model=IdeaRead, status_code=status.HTTP_201_CREATED)
async def create_idea(payload: IdeaCreate, _s: StaffPrincipalDep, svc: StudioDep) -> IdeaRead:
    idea = await svc.create_idea(
        title=payload.title,
        angle=payload.angle,
        why=payload.why,
        kind=payload.kind,
        fmt=payload.format,
        sources=payload.sources,
    )
    return IdeaRead.model_validate(idea)


@router.post("/ideas/research")
async def trigger_ideas_research(
    request: Request, _s: StaffPrincipalDep, svc: StudioDep
) -> dict[str, str]:
    state = await svc.trigger_research(origin="manual", request=request)
    return {"status": state}


@router.post("/ideas/{idea_id}/approve", response_model=AssetRead)
async def approve_idea(
    idea_id: int,
    principal: StaffPrincipalDep,
    svc: StudioDep,
    request: Request,
    kind: AssetKind = "video",
    fmt: AssetFormat = "portrait",
    auto_script: bool = False,
) -> AssetRead:
    return AssetRead.model_validate(
        await svc.approve_idea_to_asset(
            idea_id=idea_id,
            kind=kind,
            fmt=fmt,
            actor_id=principal.user_id,
            queue_script_job=auto_script,
            request=request,
        )
    )


@router.post("/ideas/{idea_id}/reject", response_model=IdeaRead)
async def reject_idea(idea_id: int, principal: StaffPrincipalDep, svc: StudioDep) -> IdeaRead:
    return IdeaRead.model_validate(
        await svc.reject_idea(idea_id=idea_id, actor_id=principal.user_id)
    )


@router.get("/assets", response_model=list[AssetRead])
async def list_assets(
    _p: CurrentPrincipalDep, svc: StudioDep, kind: str = "", review: str = "", q: str = ""
) -> list[AssetRead]:
    return [
        AssetRead.model_validate(a)
        for a in await svc.list_assets(kind=kind, review=review, query=q)
    ]


@router.post("/assets", response_model=AssetRead, status_code=status.HTTP_201_CREATED)
async def create_asset(
    payload: AssetCreate, principal: StaffPrincipalDep, svc: StudioDep, request: Request
) -> AssetRead:
    return AssetRead.model_validate(
        await svc.create_asset(
            title=payload.title,
            kind=payload.kind,
            fmt=payload.format,
            brief=payload.brief,
            voice=payload.voice,
            renderer=payload.renderer,
            theme=payload.theme,
            make_long=payload.make_long,
            make_short=payload.make_short,
            make_images=payload.make_images,
            script=payload.script,
            created_by_id=principal.user_id,
            auto_script=payload.auto_script,
            request=request,
        )
    )


@router.get("/assets/{asset_id}", response_model=AssetRead)
async def get_asset_detail(asset_id: int, _p: CurrentPrincipalDep, svc: StudioDep) -> AssetRead:
    asset = await svc.get_asset(asset_id)
    asset.script_json = normalized(asset)
    return AssetRead.model_validate(asset)


@router.put("/assets/{asset_id}/script", response_model=AssetRead)
async def save_asset_script(
    asset_id: int, payload: AssetScriptSaveRequest, _s: StaffPrincipalDep, svc: StudioDep
) -> AssetRead:
    return AssetRead.model_validate(
        await svc.update_asset_script(
            asset_id=asset_id,
            script_data=payload.script,
            voice=payload.voice,
            renderer=payload.renderer,
            music=payload.music,
            theme=payload.theme,
            make_long=payload.make_long,
            make_short=payload.make_short,
            make_images=payload.make_images,
        )
    )


@router.post("/assets/{asset_id}/rewrite", response_model=AssetRead)
async def rewrite_asset_script(
    asset_id: int, _s: StaffPrincipalDep, svc: StudioDep, request: Request
) -> AssetRead:
    return AssetRead.model_validate(await svc.queue_script(asset_id, request=request))


@router.post("/assets/{asset_id}/render", response_model=AssetRead)
async def render_asset(
    asset_id: int, _s: StaffPrincipalDep, svc: StudioDep, request: Request
) -> AssetRead:
    return AssetRead.model_validate(await svc.queue_render(asset_id, request=request))


@router.post("/assets/{asset_id}/review", response_model=AssetRead)
async def review_asset(
    asset_id: int,
    payload: AssetReviewRequest,
    _s: StaffPrincipalDep,
    svc: StudioDep,
    request: Request,
) -> AssetRead:
    return AssetRead.model_validate(
        await svc.review_asset(
            asset_id=asset_id,
            decision=payload.decision,
            feedback=payload.feedback,
            requeue_rework=payload.requeue_rework,
            request=request,
        )
    )


@router.delete("/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_asset(
    asset_id: int, principal: StaffPrincipalDep, svc: StudioDep
) -> None:
    await svc.delete_asset(asset_id, actor=principal)


@router.post("/assets/{asset_id}/images/{slot}")
async def upload_asset_slot_image(
    asset_id: int,
    slot: str,
    _s: StaffPrincipalDep,
    svc: StudioDep,
    file: Annotated[UploadFile, File(...)],
) -> dict[str, Any]:
    data = await file.read()
    img = await svc.upload_asset_image(asset_id=asset_id, slot=slot, data=data)
    return {"id": img.id, "slot": img.slot, "file_path": img.file_path}


@router.delete("/assets/{asset_id}/images/{slot}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_asset_slot_image(
    asset_id: int, slot: str, _s: StaffPrincipalDep, svc: StudioDep
) -> None:
    await svc.remove_asset_image(asset_id=asset_id, slot=slot)


@router.get("/assets/{asset_id}/file")
async def download_asset_file(
    asset_id: int,
    _p: CurrentPrincipalDep,
    svc: StudioDep,
    part: str = "long",
    download: bool = False,
) -> Response:
    asset = await svc.get_asset(asset_id)
    attr_map = {"long": "output_path", "short": "short_output_path", "images": "images_output_path"}
    rel = getattr(asset, attr_map.get(part, "output_path"))
    if not rel:
        raise NotFoundError("Asset part has not been rendered yet.", code="studio.not_rendered")
    path = resolve_media_path(rel)
    if not path.exists():
        raise NotFoundError("Rendered file not found on disk.", code="studio.file_missing")
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    headers = {"Content-Disposition": f'attachment; filename="{path.name}"'} if download else {}
    return Response(content=path.read_bytes(), media_type=ctype, headers=headers)


@router.get("/assets/{asset_id}/slide/{n}")
async def preview_asset_slide(
    asset_id: int, n: int, _p: CurrentPrincipalDep, svc: StudioDep
) -> Response:
    asset = await svc.get_asset(asset_id)
    slides = slides_from_output(asset)
    if n < 1 or n > len(slides):
        raise NotFoundError("Slide not found.", code="studio.slide_not_found")
    return Response(content=slides[n - 1], media_type="image/png")


@router.get("/assets/{asset_id}/thumb")
async def asset_thumbnail(asset_id: int, _p: CurrentPrincipalDep, svc: StudioDep) -> Response:
    asset = await svc.get_asset(asset_id)
    if not asset.has_output:
        raise NotFoundError("No output for thumbnail.", code="studio.no_thumb")
    video_rel = asset.output_path or asset.short_output_path
    if video_rel and video_rel.endswith(".mp4"):
        video_path = resolve_media_path(video_rel)
        if not video_path.exists():
            raise NotFoundError("Video file missing.", code="studio.file_missing")
        ts = int(asset.updated_at.timestamp()) if asset.updated_at else 0
        cache_path = (
            get_settings().media_root / "creative_studio" / "thumbs" / f"{asset.id}-{ts}.jpg"
        )
        if not cache_path.exists():
            ok = await asyncio.to_thread(extract_video_thumbnail, video_path, cache_path)
            if not ok:
                raise NotFoundError("Could not capture thumbnail.", code="studio.thumb_failed")
        return Response(content=cache_path.read_bytes(), media_type="image/jpeg")

    slides = slides_from_output(asset)
    if not slides:
        raise NotFoundError("No slide thumbnail.", code="studio.no_thumb")
    return Response(content=slides[0], media_type="image/png")


@router.get("/voices", response_model=list[VoiceRead])
async def list_voices(_p: CurrentPrincipalDep, svc: StudioDep) -> list[VoiceRead]:
    return [VoiceRead.model_validate(v) for v in await svc.list_voices()]


@router.post("/voices", response_model=VoiceRead, status_code=status.HTTP_201_CREATED)
async def upload_voice(
    principal: StaffPrincipalDep,
    svc: StudioDep,
    file: Annotated[UploadFile, File(...)],
    name: Annotated[str, Form()] = "My voice",
    is_default: Annotated[bool, Form()] = False,
) -> VoiceRead:
    data = await file.read()
    v = await svc.upload_voice_sample(
        name=name,
        data=data,
        filename=file.filename or "voice.wav",
        is_default=is_default,
        created_by_id=principal.user_id,
    )
    return VoiceRead.model_validate(v)


@router.post("/voices/{voice_id}/default", response_model=VoiceRead)
async def set_default_voice(voice_id: int, _s: StaffPrincipalDep, svc: StudioDep) -> VoiceRead:
    return VoiceRead.model_validate(await svc.set_default_voice(voice_id))


@router.delete("/voices/{voice_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_voice(voice_id: int, _s: StaffPrincipalDep, svc: StudioDep) -> None:
    await svc.delete_voice(voice_id)


@router.get("/voices/{voice_id}/file")
async def get_voice_file(
    voice_id: int, _p: CurrentPrincipalDep, svc: StudioDep, hear: bool = False
) -> Response:
    v = await svc.get_voice(voice_id)
    if not hear:
        if not v.sample_wav_path:
            raise NotFoundError("No voice sample stored.", code="studio.voice_missing")
        p = resolve_media_path(v.sample_wav_path)
        if not p.exists():
            raise NotFoundError("Voice sample missing on disk.", code="studio.voice_missing")
        return Response(content=p.read_bytes(), media_type="audio/wav")

    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "hear.wav"
        try:
            await asyncio.to_thread(
                narrator.narrate,
                ["Hi, this is how your videos will sound. Clear, warm, and ready to post."],
                f"clone:{voice_id}",
                out,
                voices_by_id={v.id: v},
            )
        except narrator.VoiceError as exc:
            raise ValidationError(str(exc), code="studio.voice_preview_failed") from exc
        return Response(content=out.read_bytes(), media_type="audio/wav")


@router.get("/music", response_model=list[MusicRead])
async def list_music(_p: CurrentPrincipalDep, svc: StudioDep) -> list[MusicRead]:
    return [MusicRead.model_validate(m) for m in await svc.list_music()]


@router.post("/music", response_model=MusicRead, status_code=status.HTTP_201_CREATED)
async def upload_music(
    principal: StaffPrincipalDep,
    svc: StudioDep,
    file: Annotated[UploadFile, File(...)],
    name: Annotated[str, Form()] = "Background track",
    is_default: Annotated[bool, Form()] = False,
) -> MusicRead:
    data = await file.read()
    m = await svc.upload_music_track(
        name=name,
        data=data,
        filename=file.filename or "track.mp3",
        is_default=is_default,
        created_by_id=principal.user_id,
    )
    return MusicRead.model_validate(m)


@router.post("/music/{track_id}/default", response_model=MusicRead)
async def set_default_music(track_id: int, _s: StaffPrincipalDep, svc: StudioDep) -> MusicRead:
    return MusicRead.model_validate(await svc.set_default_music(track_id))


@router.delete("/music/{track_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_music(track_id: int, _s: StaffPrincipalDep, svc: StudioDep) -> None:
    await svc.delete_music(track_id)


@router.get("/music/{track_id}/file")
async def get_music_file(track_id: int, _p: CurrentPrincipalDep, svc: StudioDep) -> Response:
    m = await svc.get_music(track_id)
    p = resolve_media_path(m.file_path)
    if not p.exists():
        raise NotFoundError("Music file missing.", code="studio.music_missing")
    ctype = mimetypes.guess_type(p.name)[0] or "audio/mpeg"
    return Response(content=p.read_bytes(), media_type=ctype)


@router.get("/skills", response_model=list[SkillRead])
async def list_skills(_p: CurrentPrincipalDep, svc: StudioDep) -> list[SkillRead]:
    return [SkillRead.model_validate(sk) for sk in await svc.list_skills()]


@router.put("/skills", response_model=SkillRead)
async def upsert_skill(
    payload: SkillUpsert, principal: AdminPrincipalDep, svc: StudioDep
) -> SkillRead:
    return SkillRead.model_validate(
        await svc.upsert_skill(
            name=payload.name,
            kind=payload.kind,
            markdown_body=payload.markdown_body,
            updated_by_id=principal.user_id,
        )
    )


@router.delete("/skills/{kind}", status_code=status.HTTP_204_NO_CONTENT)
async def reset_skill(kind: str, _a: AdminPrincipalDep, svc: StudioDep) -> None:
    await svc.reset_skill(kind)


@router.get("/production")
async def get_production(_p: CurrentPrincipalDep, svc: StudioDep) -> dict[str, Any]:
    ctx = await svc.production_context()
    return {
        "busy": ctx["production_busy"],
        "stalled": ctx["production_stalled"],
        "items": [
            {
                "id": a.id,
                "title": a.title,
                "kind": a.kind,
                "status": a.status,
                "stage": a.stage,
                "error": a.error,
            }
            for a in ctx["production"]
        ],
    }
