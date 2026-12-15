"""Creative Studio background pipeline: research -> LLM script -> render -> notify."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx
import structlog
from arq import create_pool
from arq.connections import RedisSettings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.http_client import ExternalHttpClient
from app.core.realtime import RealtimeHub
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.models.user import User
from app.modules.cms.models.cms_models import SiteSettings
from app.modules.creative_studio.media import (
    delete_media_file,
    image_slots,
    resolve_media_path,
    save_media_bytes,
)
from app.modules.creative_studio.models.studio_models import (
    AssetImage,
    CreativeAsset,
    MusicTrack,
    StudioSkill,
    StudioVoice,
)
from app.modules.creative_studio.render import (
    RenderError,
    probe_duration_seconds,
    render_image_sync,
    render_pack_sync,
    render_video_sync,
)
from app.modules.creative_studio.research import research_ideas_async
from app.modules.creative_studio.script import builtin_skill, write_script_async
from app.modules.hello_guy_ai.engine.llm_gateway import LiteLLMGateway, LLMGateway
from app.modules.hello_guy_ai.repositories.ai_repository import (
    AIConfigRepository,
    LLMModelRepository,
)
from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled
from app.modules.hello_guy_ai.services.llm_helpers import (
    complete_json_async,
    generate_image_bytes,
)
from app.modules.workspace_ops.repositories.notification_repository import (
    NotificationRepository,
)
from app.modules.workspace_ops.services.notification_service import NotificationService

logger = structlog.get_logger(__name__)


class _BoundSessionUoW(SQLAlchemyUnitOfWork):
    """Lightweight UoW bound to an already-open pipeline AsyncSession."""

    def __init__(self, active_session: AsyncSession) -> None:
        self._session = active_session

    async def commit(self) -> None:
        await self.session.commit()


async def _staff_user_ids(session: AsyncSession) -> list[int]:
    stmt = select(User.id).where(User.is_active.is_(True), User.role.in_(("Admin", "Agent")))
    return list((await session.execute(stmt)).scalars().all())


async def _notify_users(
    session: AsyncSession,
    *,
    user_ids: list[int],
    title: str,
    body: str,
    url: str,
    level: str = "info",
    realtime: RealtimeHub | None = None,
) -> None:
    if not user_ids:
        return
    svc = NotificationService(
        uow=_BoundSessionUoW(session),
        repo=NotificationRepository(session),
        realtime=realtime,
    )
    await svc.notify(
        user_ids=user_ids,
        title=title,
        body=body[:240],
        url=url,
        category="creative_studio",
        level=level,
        commit=False,
    )


async def missing_pictures(session: AsyncSession, asset: CreativeAsset) -> list[dict[str, Any]]:
    """Return recommended picture slots for `asset` that have no uploaded AssetImage."""
    have = set(
        (
            await session.execute(
                select(AssetImage.slot).where(AssetImage.asset_id == asset.id)
            )
        )
        .scalars()
        .all()
    )
    return [slot for slot in image_slots(asset) if slot["recommended"] and slot["slot"] not in have]


async def _fail_asset(
    session: AsyncSession,
    asset: CreativeAsset,
    reason: str,
    *,
    realtime: RealtimeHub | None = None,
) -> None:
    asset.status = "failed"
    asset.queued_for = ""
    asset.error = reason[:2000]
    targets = [asset.created_by_id] if asset.created_by_id else await _staff_user_ids(session)
    await _notify_users(
        session,
        user_ids=targets,
        title=f"Creative Studio failed: {asset.title}",
        body=reason[:200],
        url=f"/studio/{asset.id}",
        level="error",
        realtime=realtime,
    )
    await session.commit()


def _brand_handle(site: SiteSettings | None) -> tuple[str, str, str]:
    brand_name = site.brand_name if site else "Hello-Guys"
    tagline = site.tagline if site else ""
    youtube_url = ""
    if site and isinstance(site.social_links_json, dict):
        youtube_url = str(
            site.social_links_json.get("youtube") or site.social_links_json.get("youtube_url") or ""
        )
    if found := re.search(r"/(@[\w.-]+)", youtube_url):
        handle = found.group(1)
    else:
        handle = "@" + (re.sub(r"\W+", "", brand_name.lower()) or "helloguys")
    return brand_name, tagline, handle


async def run_research_pipeline(
    session: AsyncSession,
    *,
    cipher: CipherService,
    llm: LLMGateway,
    realtime: RealtimeHub | None = None,
    origin: str = "daily",
) -> str:
    """Gather Google News & YouTube trends and persist new ContentIdeas."""
    if not await is_ai_enabled(session):
        return "Skipped (AI mode disabled)"
    cfg = await AIConfigRepository(session).get_singleton()
    models = LLMModelRepository(session)

    async def _complete_json(**kw: Any) -> dict[str, Any]:
        return await complete_json_async(models=models, cipher=cipher, llm=llm, **kw)

    ideas, notes = await research_ideas_async(
        session=session,
        cfg=cfg,
        cipher=cipher,
        complete_json=_complete_json,
        origin=origin,
    )
    await session.flush()
    if ideas:
        staff_ids = await _staff_user_ids(session)
        await _notify_users(
            session,
            user_ids=staff_ids,
            title=f"{len(ideas)} new content idea{'s' if len(ideas) > 1 else ''} to review",
            body=", ".join(i.title for i in ideas[:3]),
            url="/studio/ideas",
            realtime=realtime,
        )
    await session.commit()
    return f"{len(ideas)} idea(s)" + (f"; {' '.join(notes)}" if notes else "")


async def run_script_pipeline(
    session: AsyncSession,
    *,
    asset_id: int,
    cipher: CipherService,
    llm: LLMGateway,
    realtime: RealtimeHub | None = None,
) -> CreativeAsset | None:
    """Write or rewrite the script for `asset_id`, and chain render if autopilot is enabled."""
    asset = await session.get(CreativeAsset, asset_id)
    if asset is None:
        return None
    if not await is_ai_enabled(session):
        asset.status = "draft"
        asset.queued_for = ""
        await session.commit()
        return asset
    asset.status = "scripting"
    asset.queued_for = ""
    await session.commit()

    site = await session.get(SiteSettings, 1)
    brand_name, tagline, _ = _brand_handle(site)
    skill_row = (
        await session.execute(select(StudioSkill).where(StudioSkill.kind == asset.kind))
    ).scalar_one_or_none()
    skill_md = skill_row.markdown_body if skill_row else builtin_skill(asset.kind)
    models = LLMModelRepository(session)

    async def _complete_json(**kw: Any) -> dict[str, Any]:
        return await complete_json_async(models=models, cipher=cipher, llm=llm, **kw)

    try:
        script = await write_script_async(
            asset=asset,
            brand_name=brand_name,
            brand_tagline=tagline,
            skill_markdown=skill_md,
            complete_json=_complete_json,
        )
    except Exception as exc:
        logger.warning("studio_script_failed", asset_id=asset_id, exc_info=True)
        await _fail_asset(session, asset, f"Could not write the script: {exc}", realtime=realtime)
        return asset

    asset.script_json = script
    asset.error = ""
    if asset.autopilot:
        missing = await missing_pictures(session, asset)
        if missing:
            asset.status = "draft"
            targets = (
                [asset.created_by_id] if asset.created_by_id else await _staff_user_ids(session)
            )
            await _notify_users(
                session,
                user_ids=targets,
                title=f"Add screenshots: {asset.title}",
                body=(
                    f"{len(missing)} picture(s) needed: "
                    f"{', '.join(m['label'] for m in missing[:3])}. Add them or render without."
                ),
                url=f"/studio/{asset.id}",
                realtime=realtime,
            )
            await session.commit()
            return asset
        await session.commit()
        return await run_render_pipeline(
            session, asset_id=asset.id, cipher=cipher, llm=llm, realtime=realtime
        )

    asset.status = "draft"
    await session.commit()
    return asset


async def run_render_pipeline(
    session: AsyncSession,
    *,
    asset_id: int,
    cipher: CipherService,
    llm: LLMGateway,
    realtime: RealtimeHub | None = None,
) -> CreativeAsset | None:
    """Render video, product video, poster carousel, or content pack for `asset_id`."""
    asset = await session.get(CreativeAsset, asset_id)
    if asset is None:
        return None
    asset.status = "rendering"
    asset.queued_for = ""
    await session.commit()

    site = await session.get(SiteSettings, 1)
    brand_name, _, handle = _brand_handle(site)
    images = list(
        (await session.execute(select(AssetImage).where(AssetImage.asset_id == asset.id)))
        .scalars()
        .all()
    )
    voices = list((await session.execute(select(StudioVoice))).scalars().all())
    tracks = list((await session.execute(select(MusicTrack))).scalars().all())
    ai_cfg = await AIConfigRepository(session).get_singleton()
    ai_on = await is_ai_enabled(session)
    models = LLMModelRepository(session)

    voices_by_id = {v.id: v for v in voices}
    default_voice = next((v for v in voices if v.is_default), None)
    tracks_by_id = {t.id: t for t in tracks}
    default_track = next((t for t in tracks if t.is_default), None)

    slug = re.sub(r"[^a-z0-9]+", "-", asset.title.lower()).strip("-")[:60] or "asset"
    outputs: dict[str, tuple[bytes, str]] = {}
    meta: dict[str, Any] = {}

    try:
        if asset.kind == "pack":
            outputs, meta = await asyncio.to_thread(
                render_pack_sync,
                asset,
                images=images,
                brand_name=brand_name,
                handle=handle,
                voices_by_id=voices_by_id,
                default_voice=default_voice,
                ai_config=ai_cfg,
                tracks_by_id=tracks_by_id,
                default_track=default_track,
            )
        elif asset.kind == "image":
            ai_bg: bytes | None = None
            has_photo = any(img.slot == "photo" for img in images)
            prompt = str((asset.script_json or {}).get("image_prompt") or "")
            if ai_on and not has_photo and prompt:
                w, h = CreativeAsset.SIZES.get(asset.format, (1080, 1350))
                size_str = "1024x1792" if h > w else "1792x1024" if w > h else "1024x1024"
                ai_bg = await generate_image_bytes(
                    models=models, cipher=cipher, prompt=prompt, size=size_str
                )
            data, ext = await asyncio.to_thread(
                render_image_sync, asset, images=images, handle=handle, ai_bg_bytes=ai_bg
            )
            outputs = {"long": (data, ext)}
        else:
            loop = asyncio.get_running_loop()

            def _sync_complete_json(**kw: Any) -> dict[str, Any]:
                fut = asyncio.run_coroutine_threadsafe(
                    complete_json_async(models=models, cipher=cipher, llm=llm, **kw),
                    loop,
                )
                return fut.result(timeout=float(kw.get("timeout", 180.0)))

            (data, ext), updated_script = await asyncio.to_thread(
                render_video_sync,
                asset,
                images=images,
                handle=handle,
                voices_by_id=voices_by_id,
                default_voice=default_voice,
                ai_config=ai_cfg,
                tracks_by_id=tracks_by_id,
                default_track=default_track,
                complete_json_fn=_sync_complete_json if ai_on else None,
            )
            outputs = {"long": (data, ext)}
            meta = updated_script
    except RenderError as exc:
        await _fail_asset(session, asset, str(exc), realtime=realtime)
        return asset
    except Exception as exc:
        logger.exception("studio_render_failed", asset_id=asset_id)
        await _fail_asset(session, asset, f"Rendering failed: {exc}", realtime=realtime)
        return asset

    attr_map = (
        ("long", "output_path"),
        ("short", "short_output_path"),
        ("images", "images_output_path"),
    )
    for part, attr in attr_map:
        old_rel = getattr(asset, attr)
        if (part in outputs or asset.kind == "pack") and old_rel:
            delete_media_file(old_rel)
            setattr(asset, attr, "")
        if part in outputs:
            raw_bytes, ext = outputs[part]
            suffix = f"-{part}" if asset.kind == "pack" else ""
            rel = f"creative_studio/outputs/{slug}-{asset.id}{suffix}.{ext}"
            save_media_bytes(rel, raw_bytes)
            setattr(asset, attr, rel)

    if meta:
        asset.script_json = {**(asset.script_json or {}), **meta}
    asset.status = "done"
    asset.error = ""
    preview_rel = asset.output_path or asset.short_output_path
    if preview_rel and preview_rel.endswith(".mp4"):
        dur = probe_duration_seconds(resolve_media_path(preview_rel))
        asset.duration = dur
        asset.duration_seconds = round(dur)
    else:
        asset.duration = None
        asset.duration_seconds = 0

    if asset.autopilot:
        asset.review = "pending"
        targets = [asset.created_by_id] if asset.created_by_id else await _staff_user_ids(session)
        await _notify_users(
            session,
            user_ids=targets,
            title=f"Ready for review: {asset.title}",
            body="Approve it, or ask for a rework with your notes.",
            url=f"/studio/{asset.id}",
            realtime=realtime,
        )
    await session.commit()
    return asset


async def enqueue_studio_job(job_name: str, *args: Any) -> bool:
    """Enqueue a Creative Studio job on arq Redis queue; return False if Redis is down."""
    settings = get_settings()
    if settings.app_env == "test":
        return False
    try:
        pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
        try:
            await pool.enqueue_job(job_name, *args)
            return True
        finally:
            await pool.aclose()
    except Exception:
        logger.warning("studio_enqueue_redis_unavailable", job_name=job_name)
        return False


async def run_in_background(
    session_factory: Any,
    realtime: RealtimeHub | None,
    coro_fn: Any,
    **kwargs: Any,
) -> None:
    """Fallback local runner when no arq worker / Redis is active."""
    settings = get_settings()
    cipher = CipherService(settings.field_encryption_key)
    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=5.0)) as client:
        llm = LiteLLMGateway(ExternalHttpClient(client))
        async with session_factory() as session:
            await coro_fn(session, cipher=cipher, llm=llm, realtime=realtime, **kwargs)


def make_background_task(
    session_factory: Any,
    realtime: RealtimeHub | None,
    coro_fn: Any,
    **kwargs: Any,
) -> asyncio.Task[None]:
    """Schedule `run_in_background` safely without fire-and-forget silent exceptions."""
    task = asyncio.create_task(run_in_background(session_factory, realtime, coro_fn, **kwargs))

    def _log_exc(t: asyncio.Task[None]) -> None:
        if not t.cancelled() and t.exception() is not None:
            logger.error("studio_background_task_error", exc_info=t.exception())

    task.add_done_callback(_log_exc)
    return task
