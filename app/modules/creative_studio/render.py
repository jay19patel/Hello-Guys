"""Renderers: Remotion for posters, HyperFrames + Remotion for videos & content packs."""

from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import structlog
from PIL import Image

from app.core.config import get_settings
from app.modules.creative_studio import explainer as explainer_mod
from app.modules.creative_studio import narrator
from app.modules.creative_studio.kinetic import hyperframes as hf
from app.modules.creative_studio.kinetic import markup, mux, plan, storyboard
from app.modules.creative_studio.kinetic.plan import FALLBACK_STICKERS, FILLER, STICKER_HINTS
from app.modules.creative_studio.kinetic.schema import Brand, VideoInfo
from app.modules.creative_studio.kinetic.transcribe import TimedWord, align, norm
from app.modules.creative_studio.media import resolve_media_path
from app.modules.creative_studio.models.studio_models import (
    AssetImage,
    CreativeAsset,
    MusicTrack,
    StudioVoice,
)
from app.modules.creative_studio.script import normalized
from app.modules.creative_studio.sounds import builtin_sound
from app.modules.hello_guy_ai.models.ai_models import AIConfig

logger = structlog.get_logger(__name__)

FPS = 30
SLIDE_S = 1.4
PACK_TAIL = 1.6
KEYWORD_SKIP = {
    "your",
    "while",
    "with",
    "from",
    "that",
    "this",
    "every",
    "into",
    "about",
    "what",
    "when",
    "does",
    "have",
    "will",
    "they",
    "them",
    "then",
    "than",
    "more",
    "just",
    "only",
    "make",
    "makes",
    "made",
    "here",
    "there",
}
POSTER_BGS = [
    "blue",
    "beige",
    "orange",
    "charcoal",
    "crimson",
    "beige",
    "blue",
    "orange",
    "charcoal",
    "crimson",
]

_REPO_ROOT = Path(__file__).resolve().parents[3]


class RenderError(Exception):
    """User-visible rendering failure."""


def _project_remotion_root() -> Path:
    configured = os.environ.get("STUDIO_REMOTION_DIR") or get_settings().studio_remotion_dir
    root = Path(configured) if configured else (_REPO_ROOT / "remotion")
    if not (root / "node_modules" / ".bin" / "remotion").exists():
        raise RenderError(f"Remotion is not installed. Run `npm ci` in {root}.")
    return root


def _project_hyperframes_root() -> Path:
    configured = os.environ.get("STUDIO_HYPERFRAMES_DIR") or get_settings().studio_hyperframes_dir
    root = Path(configured) if configured else (_REPO_ROOT / "hyperframes")
    if not (root / "node_modules" / ".bin" / "hyperframes").exists():
        raise RenderError(f"HyperFrames is not installed. Run `npm install` in {root}.")
    return root


def _hyperframes_env() -> dict[str, str]:
    env = dict(os.environ)
    if not env.get("HYPERFRAMES_BROWSER_PATH"):
        configured = get_settings().hyperframes_browser_path
        if configured:
            env["HYPERFRAMES_BROWSER_PATH"] = configured
        else:
            mac_chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
            if mac_chrome.exists():
                env["HYPERFRAMES_BROWSER_PATH"] = str(mac_chrome)
    return env


def probe_duration_seconds(path: Path) -> float:
    """Return video or audio duration in seconds via ffprobe."""
    out = subprocess.run(  # noqa: S603
        [  # noqa: S607
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    try:
        return float(out.stdout.strip() or 0)
    except ValueError:
        return 0.0


def _music_path(
    asset: CreativeAsset, tracks_by_id: dict[int, MusicTrack], default_track: MusicTrack | None
) -> Path | None:
    choice = asset.music or "auto"
    if choice == "none":
        return None
    track: MusicTrack | None = None
    if choice.isdigit():
        track = tracks_by_id.get(int(choice))
    elif choice == "auto":
        track = default_track
    if track and track.file_path:
        p = resolve_media_path(track.file_path)
        if p.exists():
            return p
    return builtin_sound("music")


def _slot_files(images: list[AssetImage]) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for img in images:
        if img.file_path:
            p = resolve_media_path(img.file_path)
            if p.exists():
                out[img.slot] = p
    return out


def _stage_file(src: Path, job: Path, name: str) -> str:
    target = f"{name}{src.suffix.lower()}"
    shutil.copyfile(src, job / target)
    return target


def _cover(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    w, h = size
    scale = max(w / img.width, h / img.height)
    resized = img.resize((math.ceil(img.width * scale), math.ceil(img.height * scale)))
    left, top = (resized.width - w) // 2, (resized.height - h) // 2
    return resized.crop((left, top, left + w, top + h))


def _number(value: str) -> tuple[float, str, str] | None:
    m = re.match(r"^\s*([^\d\s.]*)\s*([\d.,]+)\s*(\S*)\s*$", value or "")
    try:
        return (float(m.group(2).replace(",", "")), m.group(1)[:3], m.group(3)[:6]) if m else None
    except ValueError:
        return None


def _poster_story(
    slides: list[dict[str, Any]], cta: str, cover_bg: str | None
) -> list[dict[str, Any]]:
    def marked(text: str, box: bool) -> str:
        text = text.replace("!!", "!").translate(str.maketrans("", "", "[]~{}|"))
        if not box:
            return text.replace("*", "")
        return re.sub(r"\*([^*]+)\*", r"[\1]", text) if box else text

    scenes: list[dict[str, Any]] = []
    n = len(slides)
    used: set[str] = set()
    for k, slide in enumerate(slides):
        kind = str(slide.get("type", "point"))
        title = str(slide.get("title", ""))
        body = str(slide.get("body", ""))
        content: list[dict[str, Any]] = []
        if n > 1:
            content.append(
                {
                    "tag_pill": {
                        "label": "swipe →" if k == 0 else f"{k + 1:02d} / {n:02d}",
                        "color": "yellow" if k == 0 else "black",
                        "text_color": "ink" if k == 0 else "yellow",
                    }
                }
            )
        if kind == "quote":
            quote = body.strip('“”"')
            content += [{"hero": f"“{quote}”"}] + ([{"sub": f"— {title}"}] if title else [])
        else:
            content += [{"hero": marked(title, kind in ("cover", "cta"))}] if title else []
            content += [{"sub": marked(body, False)}] if body else []
        visual = None
        if kind == "stat" and (num := _number(str(slide.get("value", "")))):
            visual = {
                "chart": "number",
                "title": "",
                "prefix": num[1],
                "unit": num[2],
                "items": [{"label": " ", "value": num[0]}],
            }
        elif kind == "cta" and cta:
            visual = {"card": f"{cta} →", "color": "crimson", "enter": "bottom"}
        if visual:
            content.append(visual)
        if kind not in ("stat", "quote"):
            words = [norm(w) for w in f"{title} {body}".split()]
            hit = next(
                (
                    STICKER_HINTS[h]
                    for w in words
                    for h in STICKER_HINTS
                    if w.startswith(h) and STICKER_HINTS[h] not in used
                ),
                None,
            )
            name = hit or next(
                x
                for x in FALLBACK_STICKERS * 2
                if x not in used or len(used) >= len(FALLBACK_STICKERS)
            )
            used.add(name)
            content.append({"sticker": name, "x": 0.7, "y": 0.45, "size": 1.9})
        bg: str | dict[str, Any] = "black" if kind == "cta" else POSTER_BGS[k % len(POSTER_BGS)]
        if k == 0 and cover_bg:
            bg = {"kind": "image", "image": cover_bg, "color": "black"}
        scene: dict[str, Any] = {
            "bg": bg,
            "layout": "text_plus_window" if kind == "stat" else "left_text",
            "content": content,
            "watermark": "top_right",
        }
        keys = [
            norm(w)
            for w in re.sub(r"[*]", "", title).split()
            if 3 <= len(norm(w)) <= 7 and norm(w) not in FILLER | KEYWORD_SKIP
        ]
        if keys and scene["layout"] == "left_text":
            scene["bg_word"] = max(keys, key=len)
        scenes.append(scene)
    return scenes


def _run_remotion(root: Path, args: list[str]) -> None:
    cli = root / "node_modules" / ".bin" / "remotion"
    try:
        result = subprocess.run(  # noqa: S603
            [str(cli), *args, "--log=error", "--timeout=120000"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=25 * 60,
            env={**os.environ, "NODE_OPTIONS": "--dns-result-order=ipv4first"},
        )
    except subprocess.TimeoutExpired as exc:
        raise RenderError("Rendering took longer than 25 minutes and was stopped.") from exc
    if result.returncode != 0:
        raise RenderError("Remotion failed: " + (result.stderr or result.stdout).strip()[-800:])


def _run_hyperframes(root: Path, project_dir: Path, out_mp4: Path, fps: int) -> None:
    cli = root / "node_modules" / ".bin" / "hyperframes"
    cmd = [
        str(cli),
        "render",
        str(project_dir),
        f"--fps={fps}",
        "--quality=looks",
        "--crf=18",
        "--no-browser-gpu",
        "--output",
        str(out_mp4),
    ]
    try:
        result = subprocess.run(  # noqa: S603
            cmd, cwd=root, capture_output=True, text=True, timeout=25 * 60, env=_hyperframes_env()
        )
    except subprocess.TimeoutExpired as exc:
        raise RenderError(
            "HyperFrames rendering took longer than 25 minutes and was stopped."
        ) from exc
    if result.returncode != 0 or not out_mp4.exists():
        raise RenderError("HyperFrames failed: " + (result.stderr or result.stdout).strip()[-800:])


def _snapshot(root: Path, project: Path, times: list[float], out_dir: Path) -> list[Path]:
    cli = root / "node_modules" / ".bin" / "hyperframes"
    cmd = [
        str(cli),
        "snapshot",
        str(project),
        "--at",
        ",".join(f"{t:.2f}" for t in times),
        "--no-end",
        "-o",
        str(out_dir),
    ]
    try:
        done = subprocess.run(  # noqa: S603
            cmd, cwd=root, capture_output=True, text=True, timeout=15 * 60, env=_hyperframes_env()
        )
    except subprocess.TimeoutExpired as exc:
        raise RenderError(
            "Drawing the carousel took longer than 15 minutes and was stopped."
        ) from exc
    frames = sorted(
        out_dir.glob("frame-*.png"),
        key=lambda f: int(re.search(r"frame-(\d+)", f.name).group(1)),  # type: ignore[union-attr]
    )
    if done.returncode != 0 or len(frames) != len(times):
        raise RenderError(
            "Drawing the carousel failed: " + (done.stderr or done.stdout).strip()[-800:]
        )
    return frames


def _scene_engine(scene: Any, index: int, style: str) -> str:
    types = {el.type for el in scene.elements}
    if scene.layout == "outro":
        return "hyperframes"
    if "ui_window" in types or "character" in types or "button_state" in types:
        return "remotion"
    if index == 0 or style == "editorial" or scene.layout == "center_bracket":
        return "hyperframes"
    if types & {"chart", "quote", "compare", "events"}:
        return "hyperframes"
    return "remotion"


def _plan_segments(timeline: Any, renderer: str) -> tuple[Any, list[dict[str, Any]]]:
    scenes = list(timeline.scenes)
    fps = timeline.video.fps
    total_frames = timeline.video.duration_frames
    if renderer in ("remotion", "hyperframes"):
        return timeline, [
            {"engine": renderer, "start_frame": 0, "end_frame": total_frames, "scenes": scenes}
        ]

    engines = [_scene_engine(sc, idx, timeline.video.style) for idx, sc in enumerate(scenes)]
    if len(scenes) >= 2 and len(set(engines)) == 1:
        engines = ["remotion"] * (len(scenes) - 1) + ["hyperframes"]

    updated_scenes = []
    for idx, sc in enumerate(scenes):
        if idx > 0 and engines[idx] != engines[idx - 1] and sc.transition_in != "cut":
            sc = sc.model_copy(update={"transition_in": "cut"})
        updated_scenes.append(sc)
    timeline = timeline.model_copy(update={"scenes": updated_scenes})

    grouped: list[tuple[str, list[Any]]] = []
    for eng, sc in zip(engines, updated_scenes, strict=True):
        if grouped and grouped[-1][0] == eng:
            grouped[-1][1].append(sc)
        else:
            grouped.append((eng, [sc]))

    segments = []
    for idx, (eng, seg_scenes) in enumerate(grouped):
        sf = 0 if idx == 0 else round(seg_scenes[0].start * fps)
        ef = total_frames if idx == len(grouped) - 1 else round(grouped[idx + 1][1][0].start * fps)
        if ef > sf:
            segments.append(
                {"engine": eng, "start_frame": sf, "end_frame": ef, "scenes": seg_scenes}
            )
    return timeline, segments


def _concat_segments(segments: list[Path], out: Path, fps: int) -> None:
    if len(segments) == 1:
        shutil.move(segments[0], out)
        return
    inputs: list[str] = []
    streams: list[str] = []
    for i, seg in enumerate(segments):
        inputs += ["-i", str(seg)]
        streams.append(f"[{i}:v:0]")
    flt = f"{''.join(streams)}concat=n={len(segments)}:v=1:a=0[v]"
    done = subprocess.run(  # noqa: S603
        [  # noqa: S607
            "ffmpeg",
            "-v",
            "error",
            "-y",
            *inputs,
            "-filter_complex",
            flt,
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "fast",
            "-crf",
            "16",
            "-r",
            str(fps),
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    if done.returncode != 0 or not out.exists():
        raise RenderError(
            "Combining HyperFrames and Remotion segments failed: " + done.stderr.strip()[-500:]
        )


def _renderer_label(renderer: str, engines_used: set[str]) -> str:
    if engines_used == {"hyperframes", "remotion"}:
        return "HyperFrames + Remotion"
    if engines_used == {"hyperframes"}:
        return "HyperFrames"
    if engines_used == {"remotion"}:
        return "Remotion"
    labels = {
        "both": "HyperFrames + Remotion",
        "hyperframes": "HyperFrames",
        "remotion": "Remotion",
    }
    return labels.get(renderer, "HyperFrames + Remotion")


def render_image_sync(
    asset: CreativeAsset,
    *,
    images: list[AssetImage],
    handle: str,
    ai_bg_bytes: bytes | None = None,
) -> tuple[bytes, str]:
    """Render single poster PNG or carousel ZIP via Remotion stills."""
    script = normalized(asset)
    slides = script.get("slides") or []
    if not slides:
        raise RenderError("The poster has no slides.")
    root = _project_remotion_root()
    w, h = CreativeAsset.SIZES.get(asset.format, (1080, 1350))
    files = _slot_files(images)

    with tempfile.TemporaryDirectory(prefix="studio-") as tmp:
        job = Path(tmp)
        shutil.copytree(root / "public", job, dirs_exist_ok=True)
        cover = None
        if "photo" in files:
            cover = _stage_file(files["photo"], job, "photo")
        elif ai_bg_bytes:
            with Image.open(io.BytesIO(ai_bg_bytes)) as img:
                _cover(img.convert("RGB"), (w, h)).save(job / "photo.jpg", quality=92)
            cover = "photo.jpg"
        avatar = _stage_file(files["logo"], job, "logo") if "logo" in files else None
        story = plan.Story(
            scenes=[
                plan.StoryScene.model_validate(x)
                for x in _poster_story(slides, str(script.get("cta", "")), cover)
            ]
        )
        words: list[TimedWord] = []
        for k, scene in enumerate(story.scenes):
            toks = plan.script_of(plan.Story(scenes=[scene]))
            words += [
                TimedWord(
                    word=tok.text,
                    start=round(k * SLIDE_S + 0.15 + j * 0.02, 3),
                    end=round(k * SLIDE_S + 0.17 + j * 0.02, 3),
                )
                for j, tok in enumerate(toks)
            ]
        info = VideoInfo(
            width=w, height=h, fps=FPS, duration_frames=1, brand=Brand(handle=handle, avatar=avatar)
        )
        try:
            timeline = plan.plan(story, words, info, len(slides) * SLIDE_S, job)
        except ValueError as exc:
            raise RenderError(f"The poster could not be planned: {exc}") from exc
        (job / "props.json").write_text(json.dumps({"timeline": timeline.model_dump(mode="json")}))
        out = job / "slides"
        out.mkdir()
        frames = [
            str(min(round(sc.end * FPS) - 2, timeline.video.duration_frames - 1))
            for sc in timeline.scenes
        ]
        try:
            done = subprocess.run(  # noqa: S603
                [  # noqa: S607
                    "node", "stills.mjs", str(job / "props.json"), str(job), str(out), *frames
                ],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=15 * 60,
                env={**os.environ, "NODE_OPTIONS": "--dns-result-order=ipv4first"},
            )
        except subprocess.TimeoutExpired as exc:
            raise RenderError(
                "Drawing the slides took longer than 15 minutes and was stopped."
            ) from exc
        pages = [p.read_bytes() for p in sorted(out.glob("slide-*.png"))]
        if done.returncode != 0 or len(pages) != len(slides):
            raise RenderError(
                "Drawing the slides failed: " + (done.stderr or done.stdout).strip()[-800:]
            )

    if len(pages) == 1:
        return pages[0], "png"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, page in enumerate(pages, 1):
            zf.writestr(f"slide-{i:02d}.png", page)
    return buf.getvalue(), "zip"


def render_video_sync(
    asset: CreativeAsset,
    *,
    images: list[AssetImage],
    handle: str,
    voices_by_id: dict[int, StudioVoice],
    default_voice: StudioVoice | None,
    ai_config: AIConfig | None,
    tracks_by_id: dict[int, MusicTrack],
    default_track: MusicTrack | None,
    complete_json_fn: Callable[..., dict[str, Any]] | None = None,
) -> tuple[tuple[bytes, str], dict[str, Any]]:
    """Render short or product video via Edge/Chatterbox TTS + HyperFrames/Remotion + ffmpeg mux."""
    renderer = asset.renderer if asset.renderer in ("both", "hyperframes", "remotion") else "both"
    remotion_root = _project_remotion_root() if renderer in ("both", "remotion") else None
    hf_root = _project_hyperframes_root() if renderer in ("both", "hyperframes") else None
    configured_rem = os.environ.get("STUDIO_REMOTION_DIR") or get_settings().studio_remotion_dir
    public_src = (
        remotion_root or (Path(configured_rem) if configured_rem else (_REPO_ROOT / "remotion"))
    ) / "public"

    scenes = (asset.script_json or {}).get("scenes", [])
    if not scenes:
        raise RenderError("The script has no scenes.")
    files = _slot_files(images)
    w, h = CreativeAsset.SIZES.get(asset.format, (1080, 1920))

    with tempfile.TemporaryDirectory(prefix="studio-") as tmp:
        job = Path(tmp)
        if public_src.exists():
            shutil.copytree(public_src, job, dirs_exist_ok=True)
        try:
            units, voice_used = narrator.narrate(
                [s.get("voiceover", "") for s in scenes],
                asset.voice,
                job / "voice.wav",
                voices_by_id=voices_by_id,
                default_voice=default_voice,
                ai_config=ai_config,
            )
        except narrator.VoiceError as exc:
            raise RenderError(str(exc)) from exc

        words = narrator.timed_words(units)
        sentences_list = [u["text"] for u in units]
        if not words:
            raise RenderError("The voiceover has no words to show.")

        screens: dict[str, str] = {}
        screen_at: dict[str, int] = {}
        first = 0
        for i, scene in enumerate(scenes):
            if shot := files.get(f"scene-{i}"):
                name = _stage_file(shot, job, f"shot-{i}")
                screens[name] = str(scene.get("screen") or scene.get("voiceover") or "")[:160]
                screen_at[name] = first
            first += len(narrator.sentences([str(scene.get("voiceover") or "")]))

        avatar = _stage_file(files["logo"], job, "logo") if "logo" in files else None
        style: Literal["kinetic", "editorial"] = (
            "editorial" if asset.script_json.get("style") == "editorial" else "kinetic"
        )
        info = VideoInfo(
            width=w,
            height=h,
            fps=FPS,
            duration_frames=1,
            brand=Brand(handle=handle, avatar=avatar),
            style=style,
        )
        story = asset.script_json.get("story")
        if (
            not story
            or asset.script_json.get("story_for") != sentences_list
            or asset.script_json.get("story_screens") != sorted(screens)
        ):
            story = storyboard.plan_storyboard(
                sentences_list,
                screen_at,
                complete_json_fn=complete_json_fn,
                vertical=h > w,
                style=style,
                sticker_names=storyboard.stickers(job),
                screens=screens,
                language=narrator.language_of(" ".join(sentences_list)),
            )
        planned = None
        if story:
            try:
                planned = plan.from_sentences(story, sentences_list, info, job)
                words = align([t.text for t in plan.script_of(planned)], words)
            except (ValueError, KeyError, TypeError) as exc:
                logger.warning("storyboard_unusable", asset_id=asset.id, error=str(exc))
        chosen = planned or plan.auto_story(
            [markup.Token(x.word) for x in words], words, 3, 8, False
        )
        total = probe_duration_seconds(job / "voice.wav")
        try:
            timeline = plan.plan(chosen, words, info, total, job)
        except ValueError as exc:
            raise RenderError(f"The video could not be planned: {exc}") from exc
        if missing := plan.missing_assets(timeline, job):
            raise RenderError(f"Missing pictures: {', '.join(missing)}")

        timeline, segments = _plan_segments(timeline, renderer)
        engines_used = {seg["engine"] for seg in segments}
        renderer_used = _renderer_label(renderer, engines_used)
        updated_script = {
            **asset.script_json,
            "story": story if planned else None,
            "story_for": sentences_list,
            "story_screens": sorted(screens),
            "voice_used": voice_used,
            "renderer_used": renderer_used,
        }

        (job / "props.json").write_text(json.dumps({"timeline": timeline.model_dump(mode="json")}))
        silent, out = job / "silent.mp4", job / "out.mp4"
        seg_files: list[Path] = []
        for idx, seg in enumerate(segments):
            seg_path = silent if len(segments) == 1 else job / f"seg-{idx:02d}.mp4"
            sf, ef = seg["start_frame"], seg["end_frame"]
            if seg["engine"] == "remotion":
                if remotion_root is None:
                    raise RenderError("Remotion is not configured for this segment.")
                args = [
                    "render",
                    "src/index.ts",
                    "Kinetic",
                    str(seg_path),
                    f"--props={job / 'props.json'}",
                    f"--public-dir={job}",
                    "--codec=h264",
                    "--pixel-format=yuv420p",
                    "--crf=18",
                ]
                if len(segments) > 1:
                    args.append(f"--frames={sf}-{ef - 1}")
                _run_remotion(remotion_root, args)
            else:
                if hf_root is None:
                    raise RenderError("HyperFrames is not configured for this segment.")
                sub_tl = hf.slice_timeline(
                    timeline, seg["scenes"], sf / timeline.video.fps, ef - sf
                )
                proj_dir = hf.build_project(sub_tl, job, job / f"hf_seg_{idx:02d}", hf_root)
                _run_hyperframes(hf_root, proj_dir, seg_path, timeline.video.fps)
            seg_files.append(seg_path)
        _concat_segments(seg_files, silent, timeline.video.fps)

        (job / "sfx").mkdir(exist_ok=True)
        for sfx in ("whoosh", "click"):
            shutil.copyfile(builtin_sound(sfx), job / "sfx" / f"{sfx}.mp3")
        music = _music_path(asset, tracks_by_id, default_track)
        if music is not None:
            leveled = job / "music.wav"
            done = subprocess.run(  # noqa: S603
                [  # noqa: S607
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    str(music),
                    "-af",
                    "loudnorm=I=-23:TP=-2:LRA=11",
                    "-ar",
                    "48000",
                    str(leveled),
                ],
                capture_output=True,
                timeout=180,
            )
            music = leveled if done.returncode == 0 else music
        duration = timeline.video.duration_frames / timeline.video.fps
        cmd = mux.mux_cmd(
            silent,
            job / "voice.wav",
            out,
            duration,
            mux.AudioCfg(music_db=-8),
            music,
            mux.sfx_cues(timeline, job / "sfx"),
        )
        mix_done = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "ffmpeg",
                "-v",
                "error",
                "-y",
                *cmd,
            ],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if mix_done.returncode != 0 or not out.exists():
            raise RenderError("Mixing the audio failed: " + mix_done.stderr.strip()[-500:])
        return (out.read_bytes(), "mp4"), updated_script


def _pack_video(
    asset: CreativeAsset,
    fmt: str,
    beats: list[dict[str, Any]],
    visuals: list[Any],
    base: dict[str, Any],
    work: Path,
    root: Path,
    gsap: Path,
    staged: dict[str, Path],
    *,
    voices_by_id: dict[int, StudioVoice],
    default_voice: StudioVoice | None,
    ai_config: AIConfig | None,
    tracks_by_id: dict[int, MusicTrack],
    default_track: MusicTrack | None,
) -> tuple[bytes, str]:
    keep = [i for i, b in enumerate(beats) if b.get("say")]
    beats, visuals = [beats[i] for i in keep], [visuals[i] for i in keep]
    if not beats:
        raise RenderError("The script has nothing to say.")
    work.mkdir(parents=True)
    voice_wav = work / "voice.wav"
    try:
        units, voice_used = narrator.narrate(
            [b["say"] for b in beats],
            asset.voice,
            voice_wav,
            voices_by_id=voices_by_id,
            default_voice=default_voice,
            ai_config=ai_config,
        )
    except narrator.VoiceError as exc:
        raise RenderError(str(exc)) from exc
    total = probe_duration_seconds(voice_wav)
    end = round(total + PACK_TAIL, 3)
    spans, k = [], 0
    for b in beats:
        n = len(narrator.sentences([b["say"]]))
        spans.append(units[k : k + n])
        k += n
    starts = [0.0] + [max(0.0, sp[0]["start"] - 0.12) if sp else 0.0 for sp in spans[1:]]
    timing = [
        (
            starts[i],
            starts[i + 1] if i + 1 < len(starts) else end,
            [w for u in spans[i] for w in u["words"]],
        )
        for i in range(len(beats))
    ]
    scenes = explainer_mod.video_scenes(beats, visuals, timing, base["topic"])
    project = explainer_mod.write_project(
        {**base, "format": fmt, "end": end, "scenes": scenes}, work / "hf", gsap, staged
    )
    silent, out = work / "silent.mp4", work / "out.mp4"
    _run_hyperframes(root, project, silent, FPS)
    music = _music_path(asset, tracks_by_id, default_track)
    if music is not None:
        leveled = work / "music.wav"
        done = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(music),
                "-af",
                "loudnorm=I=-23:TP=-2:LRA=11",
                "-ar",
                "48000",
                str(leveled),
            ],
            capture_output=True,
            timeout=180,
        )
        music = leveled if done.returncode == 0 else music
    whoosh = builtin_sound("whoosh")
    sfx = [(whoosh, sc["start"]) for sc in scenes[1:]]
    cmd = mux.mux_cmd(silent, voice_wav, out, end, mux.AudioCfg(music_db=-8), music, sfx)
    mix_done = subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-y", *cmd],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=600,
    )
    if mix_done.returncode != 0 or not out.exists():
        raise RenderError("Mixing the audio failed: " + mix_done.stderr.strip()[-500:])
    return out.read_bytes(), voice_used


def render_pack_sync(
    asset: CreativeAsset,
    *,
    images: list[AssetImage],
    brand_name: str,
    handle: str,
    voices_by_id: dict[int, StudioVoice],
    default_voice: StudioVoice | None,
    ai_config: AIConfig | None,
    tracks_by_id: dict[int, MusicTrack],
    default_track: MusicTrack | None,
) -> tuple[dict[str, tuple[bytes, str]], dict[str, Any]]:
    """Render content pack parts (long 16:9, short 9:16, carousel ZIP) from one script."""
    script = normalized(asset)
    beats = script.get("beats") or []
    if not beats:
        raise RenderError("The script has no beats.")
    if not asset.parts:
        raise RenderError("Switch on at least one part: long video, short or images.")
    root = _project_hyperframes_root()
    files = _slot_files(images)
    gsap = hf._gsap_path(root)
    topic = script.get("topic") or asset.title
    base: dict[str, Any] = {
        "theme": asset.theme if asset.theme in explainer_mod.THEMES else "light",
        "topic": topic,
        "handle": handle,
        "brand": brand_name,
        "logo": "",
    }
    staged: dict[str, Path] = {}
    if src := files.get("logo"):
        staged[f"logo{src.suffix.lower()}"] = src
        base["logo"] = f"assets/logo{src.suffix.lower()}"
    visuals = []
    for i, b in enumerate(beats):
        imgs: list[str] = []
        if b["visual"]["type"] in explainer_mod.SHOT_TYPES and (src := files.get(f"beat-{i}")):
            staged[f"shot-{i}{src.suffix.lower()}"] = src
            imgs = [f"assets/shot-{i}{src.suffix.lower()}"]
        visuals.append(explainer_mod.parse_visual(b["visual"]["type"], b["visual"]["lines"], imgs))

    outputs: dict[str, tuple[bytes, str]] = {}
    meta: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="pack-") as tmp:
        job = Path(tmp)
        for part in ("long", "short"):
            if part in asset.parts:
                idx = (
                    list(range(len(beats))) if part == "long" else explainer_mod.short_beats(beats)
                )
                data, meta["voice_used"] = _pack_video(
                    asset,
                    part,
                    [beats[i] for i in idx],
                    [visuals[i] for i in idx],
                    base,
                    job / part,
                    root,
                    gsap,
                    staged,
                    voices_by_id=voices_by_id,
                    default_voice=default_voice,
                    ai_config=ai_config,
                    tracks_by_id=tracks_by_id,
                    default_track=default_track,
                )
                outputs[part] = (data, "mp4")
        if "images" in asset.parts:
            steps = [(beats[i], visuals[i]) for i in explainer_mod.post_beats(beats)]
            title = (
                asset.title
                if "*" in asset.title
                else re.sub(r"(\S+)$", r"*\1*", asset.title.strip())
            )
            scenes = explainer_mod.post_scenes(
                title, {**beats[0], "_visual": visuals[0]}, steps, topic
            )
            n_steps = len(steps) - (
                1 if steps and (steps[-1][1] or {}).get("type") == "comment" else 0
            )
            project = explainer_mod.write_project(
                {
                    **base,
                    "format": "post",
                    "end": len(scenes) * explainer_mod.SLIDE_S,
                    "scenes": scenes,
                    "topbar": f"{topic} · {n_steps} steps",
                },
                job / "post",
                gsap,
                staged,
            )
            frames = _snapshot(
                root,
                project,
                [
                    k * explainer_mod.SLIDE_S + explainer_mod.SLIDE_S - 0.2
                    for k in range(len(scenes))
                ],
                job / "slides",
            )
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for k, f in enumerate(frames, 1):
                    zf.writestr(f"slide-{k:02d}.png", f.read_bytes())
            outputs["images"], meta["slides_made"] = (buf.getvalue(), "zip"), len(frames)
    return outputs, meta


def slides_from_output(asset: CreativeAsset) -> list[bytes]:
    """Extract rendered slide PNGs from an image/pack output file."""
    rel = asset.images_output_path if asset.kind == "pack" else asset.output_path
    if not rel:
        return []
    path = resolve_media_path(rel)
    if not path.exists():
        return []
    data = path.read_bytes()
    if not path.name.endswith(".zip"):
        return [data]
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return [zf.read(n) for n in sorted(zf.namelist()) if n.endswith(".png")]


def extract_video_thumbnail(video_path: Path, out_jpg: Path) -> bool:
    """Capture a 480px wide JPEG frame at ~1s from `video_path`."""
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(  # noqa: S603
        [  # noqa: S607
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            "1",
            "-i",
            str(video_path),
            "-vframes",
            "1",
            "-vf",
            "scale=480:-2",
            "-q:v",
            "4",
            str(out_jpg),
        ],
        capture_output=True,
        timeout=30,
    )
    return res.returncode == 0 and out_jpg.exists()
