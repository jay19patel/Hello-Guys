"""SSR & HTMX routes for Creative Studio (Packs, Videos, Posters, Ideas, Voices, Music, Skills)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Request, Response, UploadFile

from app.core.dependencies import CipherDep
from app.modules.creative_studio.explainer import MOODS, VISUALS
from app.modules.creative_studio.media import image_slots
from app.modules.creative_studio.script import normalized
from app.modules.creative_studio.service_router import (
    FORMAT_LABELS,
    KIND_LABELS,
    RENDERER_LABELS,
    THEME_LABELS,
    StudioDep,
)
from app.modules.hello_guy_ai.dependencies import AIConsoleDep
from app.modules.hello_guy_ai.services.meeting_service import resolve_effective_youtube_key
from app.web.deps import WebAdminDep, WebSessionDep, redirect_see_other, render_page

router = APIRouter()

PRODUCT_SCENE_TYPES = (
    ("hook", "Hook"),
    ("problem", "Problem"),
    ("feature", "Feature + screenshot"),
    ("stat", "Big number"),
    ("quote", "Customer quote"),
    ("cta", "Call to action"),
)
BEATS = (
    ("hook", "Hook"),
    ("tension", "Tension"),
    ("turn", "Turn"),
    ("proof", "Proof / how"),
    ("cta", "Call to action"),
)
SLIDE_TYPES = (
    ("cover", "Cover"),
    ("point", "Point"),
    ("stat", "Big number"),
    ("quote", "Quote"),
    ("cta", "Call to action"),
)
MOOD_LABELS = {"base": "Normal", "sky": "Sky (big reveal)", "dark": "Dark (dramatic line)"}
EXTRA_ROWS = 2


@router.get("/studio")
async def studio_page(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
    tab: str = "everything",
    kind: str = "",
    review: str = "",
    q: str = "",
) -> Response:
    ideas = await studio.list_ideas()
    assets = await studio.list_assets(kind=kind, review=review, query=q)
    skills = await studio.list_skills_catalog()
    counts, total_count = await studio.kind_counts(review=review)
    voices = await studio.voice_choices()
    prod = await studio.production_context()
    active_nav = (
        "studio_review"
        if review == "pending"
        else ("studio_approved" if review == "approved" else "studio")
    )
    return render_page(
        request,
        "studio.html",
        session=session,
        active_module="studio",
        active_nav=active_nav,
        page_title="Creative Studio",
        tab=tab,
        kind_filter=kind,
        review_filter=review,
        q=q,
        ideas=ideas,
        assets=assets,
        skills=skills,
        kind_counts=[
            (k, KIND_LABELS[k], counts.get(k, 0)) for k in ("pack", "video", "product", "image")
        ],
        total_count=total_count,
        kinds=[(k, KIND_LABELS[k]) for k in ("pack", "video", "product", "image")],
        formats=[(k, FORMAT_LABELS[k]) for k in ("story", "portrait", "square", "landscape")],
        themes=list(THEME_LABELS.items()),
        renderers=list(RENDERER_LABELS.items()),
        voices=voices,
        **prod,
    )


@router.get("/studio/ideas")
async def studio_ideas_page(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
    console: AIConsoleDep,
    cipher: CipherDep,
    status_filter: str = "pending",
) -> Response:
    ideas = await studio.list_ideas(status_filter=status_filter)
    ai_cfg = await console.get_settings()
    topics = await studio.research_topics(ai_cfg)
    youtube_on = bool(resolve_effective_youtube_key(ai_cfg, cipher))
    prod = await studio.production_context()
    return render_page(
        request,
        "studio_ideas.html",
        session=session,
        active_module="studio",
        active_nav="studio_ideas",
        page_title="Content Ideas · Creative Studio",
        ideas=ideas,
        status_filter=status_filter,
        kinds=[(k, KIND_LABELS[k]) for k in ("pack", "video", "product", "image")],
        formats=[(k, FORMAT_LABELS[k]) for k in ("story", "portrait", "square", "landscape")],
        topics=topics,
        youtube_on=youtube_on,
        **prod,
    )


@router.get("/studio/voices")
async def studio_voices_page(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    voices = await studio.list_voices()
    return render_page(
        request,
        "studio_voices.html",
        session=session,
        active_module="studio",
        active_nav="studio_voices",
        page_title="Voices · Creative Studio",
        voices=voices,
    )


@router.get("/studio/music")
async def studio_music_page(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    tracks = await studio.list_music()
    return render_page(
        request,
        "studio_music.html",
        session=session,
        active_module="studio",
        active_nav="studio_music",
        page_title="Background Music · Creative Studio",
        tracks=tracks,
    )


@router.get("/studio/skills")
async def studio_skills_page(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    skills = await studio.list_skills_catalog()
    return render_page(
        request,
        "studio_skills.html",
        session=session,
        active_module="studio",
        active_nav="studio_skills",
        page_title="Skills · Creative Studio",
        skills=skills,
    )


@router.get("/studio/{asset_id}")
async def studio_detail_page(
    request: Request,
    asset_id: int,
    session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    asset = await studio.get_asset(asset_id)
    s = normalized(asset)
    asset.script_json = s
    source = s.get("beats") or s.get("scenes") or s.get("slides") or []
    rows = [
        {**r, "visual_text": "\n".join((r.get("visual") or {}).get("lines") or [])}
        for r in source
    ]
    if asset.kind == "image":
        blank: dict[str, Any] = {"type": "point", "title": "", "body": "", "value": ""}
    elif asset.kind == "pack":
        blank = {
            "say": "",
            "title": "",
            "visual": {"type": "none", "lines": []},
            "visual_text": "",
            "short": False,
            "mood": "base",
        }
    else:
        blank = {"type": "feature", "beat": "proof", "voiceover": "", "screen": ""}
    rows += [blank] * EXTRA_ROWS

    imgs = {img.slot: img for img in await studio.list_asset_images(asset_id)}
    slots = [{**slot, "image": imgs.get(slot["slot"])} for slot in image_slots(asset)]
    voices = await studio.voice_choices()
    tracks = await studio.list_music()
    slide_count = (
        asset.slide_count
        if asset.is_pack
        else (len(s.get("slides") or []) if asset.output_path else 0)
    )
    return render_page(
        request,
        "studio_detail.html",
        session=session,
        active_module="studio",
        active_nav="studio",
        page_title=f"{asset.title} · Creative Studio",
        asset=asset,
        script=s,
        rows=rows,
        hashtags=" ".join(s.get("hashtags") or []),
        voices=voices,
        tracks=tracks,
        slots=slots,
        missing=[x for x in slots if x["recommended"] and not x["image"]],
        renderers=list(RENDERER_LABELS.items()),
        themes=list(THEME_LABELS.items()),
        scene_types=PRODUCT_SCENE_TYPES,
        beats=BEATS,
        slide_types=SLIDE_TYPES,
        visual_types=[(k, label, how) for k, (label, how) in VISUALS.items()],
        moods=[(m, MOOD_LABELS[m]) for m in MOODS],
        slide_numbers=list(range(1, slide_count + 1)),
    )


@router.post("/web/studio/ideas")
async def web_create_idea(
    request: Request,
    _session: WebSessionDep,
    studio: StudioDep,
    title: Annotated[str, Form()],
    angle: Annotated[str, Form()] = "",
    kind: Annotated[str, Form()] = "video",
    fmt: Annotated[str, Form()] = "story",
    return_to: Annotated[str, Form()] = "/studio",
) -> Response:
    await studio.create_idea(title=title, angle=angle, kind=kind, fmt=fmt)
    return redirect_see_other(return_to, request=request)


@router.post("/web/studio/ideas/research")
async def web_research_ideas(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    if not session.ai_enabled:
        return redirect_see_other("/studio/ideas", request=request)
    await studio.trigger_research(origin="manual", request=request)
    return redirect_see_other("/studio/ideas", request=request)


@router.post("/web/studio/ideas/{idea_id}/approve")
async def web_approve_idea(
    request: Request,
    idea_id: int,
    session: WebSessionDep,
    studio: StudioDep,
    kind: Annotated[str, Form()] = "video",
    fmt: Annotated[str, Form()] = "1080x1920",
    title: Annotated[str, Form()] = "",
    angle: Annotated[str, Form()] = "",
    auto_script: Annotated[str, Form()] = "",
    return_to: Annotated[str, Form()] = "/studio",
) -> Response:
    await studio.approve_idea_to_asset(
        idea_id=idea_id,
        kind=kind,
        fmt=fmt,
        title=title,
        angle=angle,
        actor_id=session.principal.user_id,
        queue_script_job=bool(auto_script),
        request=request,
    )
    return redirect_see_other(return_to, request=request)


@router.post("/web/studio/ideas/{idea_id}/reject")
async def web_reject_idea(
    request: Request,
    idea_id: int,
    session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    await studio.reject_idea(idea_id=idea_id, actor_id=session.principal.user_id)
    return redirect_see_other("/studio/ideas", request=request)


@router.post("/web/studio/assets/create")
async def web_create_asset(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
    title: Annotated[str, Form()],
    kind: Annotated[str, Form()] = "video",
    fmt: Annotated[str, Form()] = "portrait",
    brief: Annotated[str, Form()] = "",
    script: Annotated[str, Form()] = "",
    voice: Annotated[str, Form()] = "",
    renderer: Annotated[str, Form()] = "both",
    theme: Annotated[str, Form()] = "light",
    make_long: Annotated[str, Form()] = "",
    make_short: Annotated[str, Form()] = "",
    make_images: Annotated[str, Form()] = "",
    auto_script: Annotated[str, Form()] = "",
    open_detail: Annotated[str, Form()] = "",
) -> Response:
    hook_text = (brief or script).strip() or title.strip()
    script_payload = {"hook": hook_text, "scenes": []}
    is_pack = kind == "pack"
    asset = await studio.create_asset(
        title=title,
        kind=kind,
        fmt=fmt,
        brief=brief or script,
        voice=voice,
        renderer=renderer,
        theme=theme,
        make_long=bool(make_long) if is_pack else True,
        make_short=bool(make_short) if is_pack else True,
        make_images=bool(make_images) if is_pack else True,
        script=script_payload,
        created_by_id=session.principal.user_id,
        auto_script=bool(auto_script),
        request=request,
    )
    target = f"/studio/{asset.id}" if open_detail else "/studio"
    return redirect_see_other(target, request=request)


@router.post("/web/studio/assets/{asset_id}/script")
async def web_save_asset_script(
    request: Request,
    asset_id: int,
    _session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    form = await request.form()
    asset = await studio.get_asset(asset_id)
    kind = asset.kind
    data: dict[str, Any] = {
        "caption": str(form.get("caption") or ""),
        "hashtags": str(form.get("hashtags") or "").split(),
        "cta": str(form.get("cta") or ""),
    }

    def _row_count(prefix: str) -> int:
        indices = [
            int(str(k).rsplit("_", 1)[1])
            for k in form
            if str(k).startswith(prefix) and str(k).rsplit("_", 1)[1].isdigit()
        ]
        return 1 + max(indices, default=-1)

    if kind == "pack":
        beats = []
        for i in range(_row_count("beat_")):
            beats.append(
                {
                    "say": str(form.get(f"beat_say_{i}") or ""),
                    "title": str(form.get(f"beat_title_{i}") or ""),
                    "visual": {
                        "type": str(form.get(f"beat_vtype_{i}") or "none"),
                        "lines": str(form.get(f"beat_vlines_{i}") or "").splitlines(),
                    },
                    "short": bool(form.get(f"beat_short_{i}")),
                    "mood": str(form.get(f"beat_mood_{i}") or "base"),
                }
            )
        data.update({"topic": str(form.get("topic") or ""), "beats": beats})
    elif kind in ("video", "product"):
        scenes = []
        for i in range(_row_count("scene_")):
            row: dict[str, Any] = {"voiceover": str(form.get(f"scene_voiceover_{i}") or "")}
            if kind == "product":
                row["type"] = str(form.get(f"scene_type_{i}") or "feature")
                row["screen"] = str(form.get(f"scene_screen_{i}") or "")
            else:
                row["beat"] = str(form.get(f"scene_beat_{i}") or "proof")
            scenes.append(row)
        data.update(
            {
                "product": str(form.get("product") or ""),
                "style": str(form.get("style") or "kinetic"),
                "scenes": scenes,
            }
        )
    elif kind == "image":
        slides = []
        for i in range(_row_count("slide_")):
            slides.append(
                {
                    "type": str(form.get(f"slide_type_{i}") or "point"),
                    "title": str(form.get(f"slide_title_{i}") or ""),
                    "body": str(form.get(f"slide_body_{i}") or ""),
                    "value": str(form.get(f"slide_value_{i}") or ""),
                }
            )
        data.update({"image_prompt": str(form.get("image_prompt") or ""), "slides": slides})

    await studio.update_asset_script(
        asset_id=asset_id,
        script_data=data,
        voice=str(form.get("voice") or ""),
        renderer=str(form.get("renderer") or asset.renderer),
        music=str(form.get("music") or asset.music),
        theme=str(form.get("theme") or asset.theme),
        make_long=bool(form.get("make_long")) if asset.is_pack else None,
        make_short=bool(form.get("make_short")) if asset.is_pack else None,
        make_images=bool(form.get("make_images")) if asset.is_pack else None,
    )
    if form.get("then") == "render":
        await studio.queue_render(asset_id, request=request)
    return redirect_see_other(f"/studio/{asset_id}", request=request)


@router.post("/web/studio/assets/{asset_id}/rewrite")
async def web_rewrite_asset(
    request: Request,
    asset_id: int,
    session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    if not session.ai_enabled:
        return redirect_see_other(f"/studio/{asset_id}", request=request)
    await studio.queue_script(asset_id, request=request)
    return redirect_see_other(f"/studio/{asset_id}", request=request)


@router.post("/web/studio/assets/{asset_id}/render")
async def web_render_asset(
    request: Request,
    asset_id: int,
    _session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    await studio.queue_render(asset_id, request=request)
    return redirect_see_other(f"/studio/{asset_id}", request=request)


@router.post("/web/studio/assets/{asset_id}/requeue")
async def web_requeue_asset(
    request: Request,
    asset_id: int,
    _session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    await studio.queue_again(asset_id, request=request)
    return redirect_see_other(f"/studio/{asset_id}", request=request)


@router.post("/web/studio/assets/{asset_id}/review")
async def web_review_asset(
    request: Request,
    asset_id: int,
    session: WebSessionDep,
    studio: StudioDep,
    decision: str = "",
    feedback: Annotated[str, Form()] = "",
    requeue_rework: Annotated[str, Form()] = "",
    return_to: Annotated[str, Form()] = "/studio",
) -> Response:
    chosen = decision or ("rework" if feedback else "approved")
    await studio.review_asset(
        asset_id=asset_id,
        decision=chosen,
        feedback=feedback,
        requeue_rework=bool(requeue_rework) and session.ai_enabled,
        request=request,
    )
    return redirect_see_other(return_to, request=request)


@router.post("/web/studio/assets/{asset_id}/images")
async def web_upload_asset_image(
    request: Request,
    asset_id: int,
    _session: WebSessionDep,
    studio: StudioDep,
    slot: Annotated[str, Form()],
    file: Annotated[UploadFile, File(...)],
) -> Response:
    data = await file.read()
    await studio.upload_asset_image(asset_id=asset_id, slot=slot, data=data)
    return redirect_see_other(f"/studio/{asset_id}#pictures", request=request)


@router.post("/web/studio/assets/{asset_id}/images/remove")
async def web_remove_asset_image(
    request: Request,
    asset_id: int,
    _session: WebSessionDep,
    studio: StudioDep,
    slot: Annotated[str, Form()],
) -> Response:
    await studio.remove_asset_image(asset_id=asset_id, slot=slot)
    return redirect_see_other(f"/studio/{asset_id}#pictures", request=request)


@router.post("/web/studio/assets/{asset_id}/delete")
async def web_delete_asset(
    request: Request,
    asset_id: int,
    session: WebSessionDep,
    studio: StudioDep,
) -> Response:
    await studio.delete_asset(asset_id, actor=session.principal)
    return redirect_see_other("/studio", request=request)


@router.post("/web/studio/voices")
async def web_upload_voice(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
    file: Annotated[UploadFile, File(...)],
    name: Annotated[str, Form()] = "My voice",
    is_default: Annotated[str, Form()] = "",
) -> Response:
    data = await file.read()
    await studio.upload_voice_sample(
        name=name,
        data=data,
        filename=file.filename or "voice.wav",
        is_default=bool(is_default),
        created_by_id=session.principal.user_id,
    )
    return redirect_see_other("/studio/voices", request=request)


@router.post("/web/studio/voices/{voice_id}/default")
async def web_default_voice(
    request: Request, voice_id: int, _session: WebSessionDep, studio: StudioDep
) -> Response:
    await studio.set_default_voice(voice_id)
    return redirect_see_other("/studio/voices", request=request)


@router.post("/web/studio/voices/{voice_id}/delete")
async def web_delete_voice(
    request: Request, voice_id: int, _session: WebSessionDep, studio: StudioDep
) -> Response:
    await studio.delete_voice(voice_id)
    return redirect_see_other("/studio/voices", request=request)


@router.post("/web/studio/music")
async def web_upload_music(
    request: Request,
    session: WebSessionDep,
    studio: StudioDep,
    file: Annotated[UploadFile, File(...)],
    name: Annotated[str, Form()] = "Background track",
    is_default: Annotated[str, Form()] = "",
) -> Response:
    data = await file.read()
    await studio.upload_music_track(
        name=name,
        data=data,
        filename=file.filename or "track.mp3",
        is_default=bool(is_default),
        created_by_id=session.principal.user_id,
    )
    return redirect_see_other("/studio/music", request=request)


@router.post("/web/studio/music/{track_id}/default")
async def web_default_music(
    request: Request, track_id: int, _session: WebSessionDep, studio: StudioDep
) -> Response:
    await studio.set_default_music(track_id)
    return redirect_see_other("/studio/music", request=request)


@router.post("/web/studio/music/{track_id}/delete")
async def web_delete_music(
    request: Request, track_id: int, _session: WebSessionDep, studio: StudioDep
) -> Response:
    await studio.delete_music(track_id)
    return redirect_see_other("/studio/music", request=request)


@router.post("/web/studio/skills")
async def web_save_skill(
    request: Request,
    session: WebAdminDep,
    studio: StudioDep,
    kind: Annotated[str, Form()],
    content: Annotated[str, Form()] = "",
    action: Annotated[str, Form()] = "save",
) -> Response:
    if action == "reset":
        await studio.reset_skill(kind)
    elif content.strip():
        await studio.upsert_skill(
            name=kind,
            kind=kind,
            markdown_body=content.strip()[:20000],
            updated_by_id=session.principal.user_id,
        )
    return redirect_see_other("/studio/skills", request=request)
