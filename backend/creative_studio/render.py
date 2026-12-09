"""Renderers: Remotion for posters, HyperFrames + Remotion + Chatterbox/Edge voiceover for videos, and HyperFrames for
content packs (long video + short + carousel from one script). Each returns bytes; tasks.py saves the files and the status."""

import base64
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from django.conf import settings

from creative_studio.models import CreativeAsset

logger = logging.getLogger(__name__)

FPS = 30
class RenderError(Exception):
    """Shown to the user on the asset page."""


def _brand() -> dict:
    from cms.models import SiteSettings

    site = SiteSettings.get_solo()
    return {"name": site.brand_name, "email": site.contact_email, "phone": site.phone_number}


def music_path(asset: CreativeAsset) -> Path | None:
    """The music bed for a video: none, a chosen upload, the default upload, or the built-in track."""
    from creative_studio.models import MusicTrack
    from creative_studio.sounds import builtin_sound

    choice = asset.music or "auto"
    if choice == "none":
        return None
    track = MusicTrack.objects.filter(pk=int(choice)).first() if choice.isdigit() else (
        MusicTrack.objects.filter(is_default=True).first() if choice == "auto" else None)
    if track and track.file and Path(track.file.path).exists():
        return Path(track.file.path)
    return builtin_sound("music")


def _slot_files(asset: CreativeAsset) -> dict[str, Path]:
    """Attached pictures by slot ("logo", "photo", "scene-2", "section-1")."""
    if not asset.pk:  # unsaved (previews, tests): nothing attached yet
        return {}
    return {img.slot: Path(img.file.path) for img in asset.images.all() if img.file}


# ---- image -----------------------------------------------------------------------------------

def _ai_background(prompt: str, size: tuple[int, int]):
    """A picture from the default Image model (AI → Models), or None to use the brand gradient."""
    from PIL import Image

    from hello_guy_ai.models import LLMModel

    model = LLMModel.default(LLMModel.Kind.IMAGE)
    if model is None or not prompt:
        return None
    w, h = size
    shape = "1024x1792" if h > w else "1792x1024" if w > h else "1024x1024"
    try:
        import litellm
        import requests

        item = litellm.image_generation(prompt=prompt, model=model.model_id, size=shape, n=1, timeout=120,
                                        **model.connection_kwargs()).data[0]
        raw = base64.b64decode(item.b64_json) if getattr(item, "b64_json", None) else requests.get(item.url, timeout=60).content
        img = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:  # a failed picture must not fail the design: fall back to the gradient
        logger.warning("Image model %s failed; using the brand gradient", model.name, exc_info=True)
        return None
    return _cover(img, size)


def _cover(img, size: tuple[int, int]):
    """Scale to fill, then centre-crop (like CSS object-fit: cover)."""
    w, h = size
    scale = max(w / img.width, h / img.height)
    img = img.resize((math.ceil(img.width * scale), math.ceil(img.height * scale)))
    left, top = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((left, top, left + w, top + h))


SLIDE_S = 1.4  # seconds each poster slide animates before its still is taken (everything has landed by then)
KEYWORD_SKIP = {"your", "while", "with", "from", "that", "this", "every", "into", "about", "what", "when", "does", "have",
                "will", "they", "them", "then", "than", "more", "just", "only", "make", "makes", "made", "here", "there"}
POSTER_BGS = ["blue", "beige", "orange", "charcoal", "crimson", "beige", "blue", "orange", "charcoal", "crimson"]


def _number(value: str) -> tuple[float, str, str] | None:
    """"70%" -> (70, "", "%"), "₹2.5L" -> (2.5, "₹", "L"), "3x" -> (3, "", "x"); None when there is no number."""
    m = re.match(r"^\s*([^\d\s.]*)\s*([\d.,]+)\s*(\S*)\s*$", value or "")
    try:
        return (float(m.group(2).replace(",", "")), m.group(1)[:3], m.group(3)[:6]) if m else None
    except ValueError:
        return None


def _poster_story(slides: list[dict], cta: str, cover_bg: str | None) -> list[dict]:
    """Storyboard scenes for poster slides: the same kinetic look as the videos (flat colour, highlighter, 3D sticker,
    a number that counts up), one scene per slide."""
    from creative_studio.kinetic.plan import FALLBACK_STICKERS, FILLER, STICKER_HINTS
    from creative_studio.kinetic.transcribe import norm

    def marked(text: str, box: bool) -> str:  # the script's *stars* become a highlight box or a highlighter stroke
        text = text.replace("!!", "!").translate(str.maketrans("", "", "[]~{}|"))
        if text.count("*") % 2:  # an unpaired star would break the markup
            return text.replace("*", "")
        return re.sub(r"\*([^*]+)\*", r"[\1]", text) if box else text

    scenes, n, used = [], len(slides), set()
    for k, slide in enumerate(slides):
        kind, title, body = slide.get("type", "point"), slide.get("title", ""), slide.get("body", "")
        content: list[dict] = []
        if n > 1:
            content.append({"tag_pill": {"label": "swipe →" if k == 0 else f"{k + 1:02d} / {n:02d}",
                                         "color": "yellow" if k == 0 else "black", "text_color": "ink" if k == 0 else "yellow"}})
        if kind == "quote":
            quote = body.strip('“”"')
            content += [{"hero": f"“{quote}”"}] + ([{"sub": f"— {title}"}] if title else [])
        else:
            content += [{"hero": marked(title, kind in ("cover", "cta"))}] if title else []
            content += [{"sub": marked(body, False)}] if body else []
        visual = None
        if kind == "stat" and (num := _number(slide.get("value", ""))):
            visual = {"chart": "number", "title": "", "prefix": num[1], "unit": num[2],
                      "items": [{"label": " ", "value": num[0]}]}
        elif kind == "cta" and cta:
            visual = {"card": f"{cta} →", "color": "crimson", "enter": "bottom"}
        if visual:
            content.append(visual)
        if kind not in ("stat", "quote"):
            words = [norm(w) for w in f"{title} {body}".split()]
            hit = next((STICKER_HINTS[h] for w in words for h in STICKER_HINTS if w.startswith(h) and STICKER_HINTS[h] not in used), None)
            name = hit or next(x for x in FALLBACK_STICKERS * 2 if x not in used or len(used) >= len(FALLBACK_STICKERS))
            used.add(name)
            content.append({"sticker": name, "x": 0.7, "y": 0.45, "size": 1.9})
        bg: str | dict = "black" if kind == "cta" else POSTER_BGS[k % len(POSTER_BGS)]
        if k == 0 and cover_bg:
            bg = {"kind": "image", "image": cover_bg, "color": "black"}
        scene = {"bg": bg, "layout": "text_plus_window" if kind == "stat" else "left_text", "content": content,
                 "watermark": "top_right"}
        keys = [norm(w) for w in re.sub(r"[*]", "", title).split() if 3 <= len(norm(w)) <= 7 and norm(w) not in FILLER | KEYWORD_SKIP]
        if keys and scene["layout"] == "left_text":  # a huge outline word behind fills the lower half like a poster
            scene["bg_word"] = max(keys, key=len)
        scenes.append(scene)
    return scenes


def render_image(asset: CreativeAsset) -> tuple[bytes, str]:
    """A poster, or a carousel of posters (a ZIP of PNGs), drawn by
    the kinetic renderer so posters and videos share one look. Each slide is a scene; its still is taken once the
    words, highlighter, sticker and counters have landed."""
    from creative_studio.kinetic import plan
    from creative_studio.kinetic.schema import Brand, VideoInfo
    from creative_studio.kinetic.transcribe import TimedWord
    from creative_studio.script import normalized

    asset.script = normalized(asset)  # older single images become a one-slide poster
    slides = asset.script.get("slides") or []
    if not slides:
        raise RenderError("The poster has no slides.")
    root, (w, h), files = _remotion_root(), asset.size, _slot_files(asset)
    with tempfile.TemporaryDirectory(prefix="studio-") as tmp:
        job = Path(tmp)
        shutil.copytree(root / "public", job, dirs_exist_ok=True)
        cover = None
        if "photo" in files:
            cover = _stage_file(files["photo"], job, "photo")
        elif (made := _ai_background(asset.script.get("image_prompt", ""), (w, h))) is not None:
            made.save(job / "photo.jpg", quality=92)
            cover = "photo.jpg"
        avatar = _stage_file(files["logo"], job, "logo") if "logo" in files else None
        story = plan.Story(scenes=[plan.StoryScene.model_validate(x)
                                   for x in _poster_story(slides, asset.script.get("cta", ""), cover)])
        words, t = [], 0.0
        for k, scene in enumerate(story.scenes):  # made-up times: every word of a slide lands in its first half second
            toks = plan.script_of(plan.Story(scenes=[scene]))
            words += [TimedWord(word=tok.text, start=round(k * SLIDE_S + 0.15 + j * 0.02, 3),
                                end=round(k * SLIDE_S + 0.17 + j * 0.02, 3)) for j, tok in enumerate(toks)]
        info = VideoInfo(width=w, height=h, fps=FPS, duration_frames=1, brand=Brand(handle=_handle(), avatar=avatar))
        try:
            timeline = plan.plan(story, words, info, len(slides) * SLIDE_S, job)
        except ValueError as exc:
            raise RenderError(f"The poster could not be planned: {exc}") from exc
        (job / "props.json").write_text(json.dumps({"timeline": timeline.model_dump(mode="json")}))
        out = job / "slides"
        out.mkdir()
        frames = [str(min(round(sc.end * FPS) - 2, timeline.video.duration_frames - 1)) for sc in timeline.scenes]
        try:
            done = subprocess.run(["node", "stills.mjs", str(job / "props.json"), str(job), str(out), *frames], cwd=root,
                                  capture_output=True, text=True, timeout=15 * 60,
                                  env={**os.environ, "NODE_OPTIONS": "--dns-result-order=ipv4first"})
        except subprocess.TimeoutExpired:
            raise RenderError("Drawing the slides took longer than 15 minutes and was stopped.") from None
        pages = [p.read_bytes() for p in sorted(out.glob("slide-*.png"))]
        if done.returncode != 0 or len(pages) != len(slides):
            raise RenderError("Drawing the slides failed: " + (done.stderr or done.stdout).strip()[-800:])
    if len(pages) == 1:
        return pages[0], "png"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, page in enumerate(pages, 1):
            zf.writestr(f"slide-{i:02d}.png", page)
    return buf.getvalue(), "zip"


def slides_from_output(asset: CreativeAsset) -> list[bytes]:
    """The rendered slides as PNG bytes (one PNG, or every PNG in the ZIP; a pack's carousel ZIP)."""
    field = asset.images_output if asset.kind == CreativeAsset.Kind.PACK else asset.output
    if not field:
        return []
    with field.open("rb") as fh:
        data = fh.read()
    if not field.name.endswith(".zip"):
        return [data]
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return [zf.read(n) for n in sorted(zf.namelist()) if n.endswith(".png")]


# ---- video -----------------------------------------------------------------------------------

def _seconds(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                         capture_output=True, text=True, timeout=30)
    return float(out.stdout.strip() or 0)


def _stage_file(src: Path, job: Path, name: str) -> str:
    """Copy a file into the render folder (Remotion's public dir) and return the name the composition uses."""
    target = f"{name}{src.suffix.lower()}"
    shutil.copyfile(src, job / target)
    return target


def _handle() -> str:
    """The brand's social handle for the watermark and end screen: the YouTube @handle, else the brand name."""
    from cms.models import SiteSettings

    site = SiteSettings.get_solo()
    if found := re.search(r"/(@[\w.-]+)", site.youtube_url or ""):
        return found.group(1)
    return "@" + re.sub(r"\W+", "", site.brand_name.lower())


def _remotion_root() -> Path:
    root = Path(settings.STUDIO_REMOTION_DIR)
    if not (root / "node_modules" / ".bin" / "remotion").exists():
        raise RenderError(f"Remotion is not installed. Run `npm ci` in {root}.")
    return root


def _hyperframes_root() -> Path:
    root = Path(getattr(settings, "STUDIO_HYPERFRAMES_DIR", Path(settings.STUDIO_REMOTION_DIR).parent / "hyperframes"))
    if not (root / "node_modules" / ".bin" / "hyperframes").exists():
        raise RenderError(f"HyperFrames is not installed. Run `npm install` in {root}.")
    return root


def _remotion(root: Path, args: list[str]) -> None:
    cli = root / "node_modules" / ".bin" / "remotion"
    try:
        result = subprocess.run(
            [str(cli), *args, "--log=error", "--timeout=120000"], cwd=root, capture_output=True, text=True, timeout=25 * 60,
            # Node 18 (Debian) resolves localhost to ::1 first while Remotion's asset server listens on IPv4.
            env={**os.environ, "NODE_OPTIONS": "--dns-result-order=ipv4first"},
        )
    except subprocess.TimeoutExpired:
        raise RenderError("Rendering took longer than 25 minutes and was stopped.") from None
    if result.returncode != 0:
        raise RenderError("Remotion failed: " + (result.stderr or result.stdout).strip()[-800:])


def _hyperframes_env() -> dict[str, str]:
    env = dict(os.environ)
    if not env.get("HYPERFRAMES_BROWSER_PATH"):
        mac_chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if mac_chrome.exists():
            env["HYPERFRAMES_BROWSER_PATH"] = str(mac_chrome)
    return env


def _hyperframes(root: Path, project_dir: Path, out_mp4: Path, fps: int) -> None:
    cli = root / "node_modules" / ".bin" / "hyperframes"
    cmd = [
        str(cli), "render", str(project_dir), f"--fps={fps}", "--quality=looks", "--crf=18",
        "--no-browser-gpu", "--output", str(out_mp4),
    ]
    try:
        result = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=25 * 60, env=_hyperframes_env())
    except subprocess.TimeoutExpired:
        raise RenderError("HyperFrames rendering took longer than 25 minutes and was stopped.") from None
    if result.returncode != 0 or not out_mp4.exists():
        raise RenderError("HyperFrames failed: " + (result.stderr or result.stdout).strip()[-800:])


def _scene_engine(scene, index: int, style: str) -> str:
    """Pick the natural engine for one scene in hybrid ("both") mode:
    HyperFrames shines at editorial, hook/outro, center-bracket & data-chart GSAP scenes;
    Remotion shines at interactive app-window mockups, stickers & kinetic body sequences."""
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


def _plan_segments(timeline, renderer: str):
    """Split `timeline` into contiguous engine segments (`remotion` / `hyperframes`), forcing `"cut"` at boundaries."""
    scenes = list(timeline.scenes)
    fps = timeline.video.fps
    total_frames = timeline.video.duration_frames
    if renderer in ("remotion", "hyperframes"):
        return timeline, [{"engine": renderer, "start_frame": 0, "end_frame": total_frames, "scenes": scenes}]

    engines = [_scene_engine(sc, idx, timeline.video.style) for idx, sc in enumerate(scenes)]
    if len(scenes) >= 2 and len(set(engines)) == 1:
        # Always engage both engines in hybrid mode when there are 2+ scenes (Remotion body + HyperFrames outro).
        engines = ["remotion"] * (len(scenes) - 1) + ["hyperframes"]

    # Force a clean "cut" wherever the engine switches so crossfades/wipes never expect an unmounted prior scene.
    updated_scenes = []
    for idx, sc in enumerate(scenes):
        if idx > 0 and engines[idx] != engines[idx - 1] and sc.transition_in != "cut":
            sc = sc.model_copy(update={"transition_in": "cut"})
        updated_scenes.append(sc)
    timeline = timeline.model_copy(update={"scenes": updated_scenes})

    grouped: list[tuple[str, list]] = []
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
            segments.append({"engine": eng, "start_frame": sf, "end_frame": ef, "scenes": seg_scenes})
    return timeline, segments


def _concat_segments(segments: list[Path], out: Path, fps: int) -> None:
    """Stitch H.264 silent video segments cleanly with re-encoded uniform timebase/SPS."""
    if len(segments) == 1:
        shutil.move(segments[0], out)
        return
    inputs: list[str] = []
    streams: list[str] = []
    for i, seg in enumerate(segments):
        inputs += ["-i", str(seg)]
        streams.append(f"[{i}:v:0]")
    flt = f"{''.join(streams)}concat=n={len(segments)}:v=1:a=0[v]"
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", flt, "-map", "[v]",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "16", "-r", str(fps), str(out)],
        capture_output=True, text=True, timeout=600,
    )
    if done.returncode != 0 or not out.exists():
        raise RenderError("Combining HyperFrames and Remotion segments failed: " + done.stderr.strip()[-500:])


def _renderer_label(renderer: str, engines_used: set[str]) -> str:
    if engines_used == {"hyperframes", "remotion"}:
        return "HyperFrames + Remotion"
    if engines_used == {"hyperframes"}:
        return "HyperFrames"
    if engines_used == {"remotion"}:
        return "Remotion"
    return CreativeAsset.Renderer(renderer).label if renderer in CreativeAsset.Renderer.values else "HyperFrames + Remotion"


def render_video(asset: CreativeAsset) -> tuple[bytes, str]:
    """Kinetic typography video (short or SaaS product) rendered with HyperFrames + Remotion (or either alone):
    the voiceover is spoken (Edge / Chatterbox) and every word appears on screen as it is said, in scenes the LLM
    storyboarded; music ducks under the voice, -14 LUFS."""
    from creative_studio import narrator
    from creative_studio.kinetic import hyperframes as hf, markup, mux, plan, storyboard
    from creative_studio.kinetic.schema import Brand, VideoInfo
    from creative_studio.kinetic.transcribe import align
    from creative_studio.sounds import builtin_sound

    renderer = asset.renderer if asset.renderer in CreativeAsset.Renderer.values else CreativeAsset.Renderer.BOTH
    remotion_root = _remotion_root() if renderer in (CreativeAsset.Renderer.BOTH, CreativeAsset.Renderer.REMOTION) else None
    hf_root = _hyperframes_root() if renderer in (CreativeAsset.Renderer.BOTH, CreativeAsset.Renderer.HYPERFRAMES) else None
    public_src = (remotion_root or Path(settings.STUDIO_REMOTION_DIR)) / "public"

    scenes = asset.script.get("scenes", [])
    files = _slot_files(asset)
    w, h = asset.size
    with tempfile.TemporaryDirectory(prefix="studio-") as tmp:
        job = Path(tmp)
        if public_src.exists():
            shutil.copytree(public_src, job, dirs_exist_ok=True)  # fonts, stickers, textures, sfx
        try:
            units, voice_used = narrator.narrate([s.get("voiceover", "") for s in scenes], asset.voice, job / "voice.wav")
        except narrator.VoiceError as exc:
            raise RenderError(str(exc)) from exc
        words, sentences = narrator.timed_words(units), [u["text"] for u in units]
        if not words:
            raise RenderError("The voiceover has no words to show.")
        screens, screen_at, first = {}, {}, 0  # screenshot file -> what it shows / the sentence that says it
        for i, scene in enumerate(scenes):
            if shot := files.get(f"scene-{i}"):
                name = _stage_file(shot, job, f"shot-{i}")
                screens[name], screen_at[name] = (scene.get("screen") or scene.get("voiceover", ""))[:160], first
            first += len(narrator.sentences([scene.get("voiceover", "")]))
        avatar = _stage_file(files["logo"], job, "logo") if "logo" in files else None
        style = asset.script.get("style") if asset.script.get("style") in ("kinetic", "editorial") else "kinetic"
        info = VideoInfo(width=w, height=h, fps=FPS, duration_frames=1, brand=Brand(handle=_handle(), avatar=avatar),
                         style=style)
        story = asset.script.get("story")
        if not story or asset.script.get("story_for") != sentences or asset.script.get("story_screens") != sorted(screens):
            story = storyboard.plan_storyboard(sentences, screen_at, vertical=h > w, style=style, sticker_names=storyboard.stickers(job),
                                               screens=screens, language=narrator.language_of(" ".join(sentences)))
        planned = None
        if story:
            try:
                planned = plan.from_sentences(story, sentences, info, job)
                words = align([t.text for t in plan.script_of(planned)], words)
            except (ValueError, KeyError, TypeError) as exc:
                logger.warning("Storyboard for asset %s not usable (%s); planning by rule", asset.pk, exc)
        chosen = planned or plan.auto_story([markup.Token(x.word) for x in words], words, 3, 8, False)
        total = _seconds(job / "voice.wav")
        try:
            timeline = plan.plan(chosen, words, info, total, job)
        except ValueError as exc:
            raise RenderError(f"The video could not be planned: {exc}") from exc
        if missing := plan.missing_assets(timeline, job):
            raise RenderError(f"Missing pictures: {', '.join(missing)}")

        timeline, segments = _plan_segments(timeline, renderer)
        engines_used = {seg["engine"] for seg in segments}
        renderer_used = _renderer_label(renderer, engines_used)
        asset.script = {
            **asset.script,
            "story": story if planned else None,
            "story_for": sentences,
            "story_screens": sorted(screens),
            "voice_used": voice_used,
            "renderer_used": renderer_used,
        }
        CreativeAsset.objects.filter(pk=asset.pk).update(script=asset.script)

        (job / "props.json").write_text(json.dumps({"timeline": timeline.model_dump(mode="json")}))
        silent, out = job / "silent.mp4", job / "out.mp4"
        seg_files: list[Path] = []
        for idx, seg in enumerate(segments):
            seg_path = silent if len(segments) == 1 else job / f"seg-{idx:02d}.mp4"
            sf, ef = seg["start_frame"], seg["end_frame"]
            if seg["engine"] == "remotion":
                assert remotion_root is not None
                args = [
                    "render", "src/index.ts", "Kinetic", str(seg_path), f"--props={job / 'props.json'}",
                    f"--public-dir={job}", "--codec=h264", "--pixel-format=yuv420p", "--crf=18",
                ]
                if len(segments) > 1:
                    args.append(f"--frames={sf}-{ef - 1}")
                _remotion(remotion_root, args)
            else:
                assert hf_root is not None
                sub_tl = hf.slice_timeline(timeline, seg["scenes"], sf / timeline.video.fps, ef - sf)
                proj_dir = hf.build_project(sub_tl, job, job / f"hf_seg_{idx:02d}", hf_root)
                _hyperframes(hf_root, proj_dir, seg_path, timeline.video.fps)
            seg_files.append(seg_path)
        _concat_segments(seg_files, silent, timeline.video.fps)

        for sfx in ("whoosh", "click"):
            shutil.copyfile(builtin_sound(sfx), job / "sfx" / f"{sfx}.mp3")
        music = music_path(asset)
        if music is not None:  # uploaded tracks come at any loudness: level them first, so the bed level means the same
            leveled = job / "music.wav"
            done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(music), "-af", "loudnorm=I=-23:TP=-2:LRA=11",
                                   "-ar", "48000", str(leveled)], capture_output=True, timeout=180)
            music = leveled if done.returncode == 0 else music
        duration = timeline.video.duration_frames / timeline.video.fps
        cmd = mux.mux_cmd(silent, job / "voice.wav", out, duration, mux.AudioCfg(music_db=-8), music,
                          mux.sfx_cues(timeline, job / "sfx"))
        done = subprocess.run(["ffmpeg", "-v", "error", "-y", *cmd], capture_output=True, text=True, timeout=600)
        if done.returncode != 0 or not out.exists():
            raise RenderError("Mixing the audio failed: " + done.stderr.strip()[-500:])
        return out.read_bytes(), "mp4"


RENDERERS = {CreativeAsset.Kind.IMAGE: render_image, CreativeAsset.Kind.VIDEO: render_video, CreativeAsset.Kind.PRODUCT: render_video}


# ---- content pack ----------------------------------------------------------------------------

PACK_TAIL = 1.6  # seconds the last scene stays after the voice ends


def _snapshot(root: Path, project: Path, times: list[float], out_dir: Path) -> list[Path]:
    cli = root / "node_modules" / ".bin" / "hyperframes"
    cmd = [str(cli), "snapshot", str(project), "--at", ",".join(f"{t:.2f}" for t in times), "--no-end", "-o", str(out_dir)]
    try:
        done = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=15 * 60, env=_hyperframes_env())
    except subprocess.TimeoutExpired:
        raise RenderError("Drawing the carousel took longer than 15 minutes and was stopped.") from None
    frames = sorted(out_dir.glob("frame-*.png"), key=lambda f: int(re.search(r"frame-(\d+)", f.name).group(1)))
    if done.returncode != 0 or len(frames) != len(times):
        raise RenderError("Drawing the carousel failed: " + (done.stderr or done.stdout).strip()[-800:])
    return frames


def _pack_video(asset: CreativeAsset, fmt: str, beats: list[dict], visuals: list, base: dict, work: Path, root: Path,
                gsap: Path, staged: dict[str, Path]) -> tuple[bytes, str]:
    """One video of the pack: the beats' narration in one voice track, each beat on screen from its first word."""
    from creative_studio import explainer as X, narrator
    from creative_studio.kinetic import mux
    from creative_studio.sounds import builtin_sound

    keep = [i for i, b in enumerate(beats) if b.get("say")]  # a beat with nothing to say has no time in a video
    beats, visuals = [beats[i] for i in keep], [visuals[i] for i in keep]
    if not beats:
        raise RenderError("The script has nothing to say.")
    work.mkdir(parents=True)
    voice = work / "voice.wav"
    try:
        units, voice_used = narrator.narrate([b["say"] for b in beats], asset.voice, voice)
    except narrator.VoiceError as exc:
        raise RenderError(str(exc)) from exc
    total = _seconds(voice)
    end = round(total + PACK_TAIL, 3)
    spans, k = [], 0
    for b in beats:
        n = len(narrator.sentences([b["say"]]))
        spans.append(units[k:k + n])
        k += n
    starts = [0.0] + [max(0.0, sp[0]["start"] - 0.12) if sp else 0.0 for sp in spans[1:]]
    timing = [(starts[i], starts[i + 1] if i + 1 < len(starts) else end, [w for u in spans[i] for w in u["words"]])
              for i in range(len(beats))]
    scenes = X.video_scenes(beats, visuals, timing, base["topic"])
    project = X.write_project({**base, "format": fmt, "end": end, "scenes": scenes}, work / "hf", gsap, staged)
    silent, out = work / "silent.mp4", work / "out.mp4"
    _hyperframes(root, project, silent, FPS)
    music = music_path(asset)
    if music is not None:  # uploaded tracks come at any loudness: level them first
        leveled = work / "music.wav"
        done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(music), "-af", "loudnorm=I=-23:TP=-2:LRA=11",
                               "-ar", "48000", str(leveled)], capture_output=True, timeout=180)
        music = leveled if done.returncode == 0 else music
    whoosh = builtin_sound("whoosh")
    sfx = [(whoosh, sc["start"]) for sc in scenes[1:]]
    cmd = mux.mux_cmd(silent, voice, out, end, mux.AudioCfg(music_db=-8), music, sfx)
    done = subprocess.run(["ffmpeg", "-v", "error", "-y", *cmd], capture_output=True, text=True, timeout=600)
    if done.returncode != 0 or not out.exists():
        raise RenderError("Mixing the audio failed: " + done.stderr.strip()[-500:])
    return out.read_bytes(), voice_used


def render_pack(asset: CreativeAsset) -> tuple[dict[str, tuple[bytes, str]], dict]:
    """A content pack from its one script: {"long": (mp4, "mp4"), "short": …, "images": (zip, "zip")} for the parts
    switched on, plus what to remember in the script (voice used, slide count)."""
    from creative_studio import explainer as X
    from creative_studio.kinetic.hyperframes import _gsap_path
    from creative_studio.script import normalized

    script = normalized(asset)
    beats = script.get("beats") or []
    if not beats:
        raise RenderError("The script has no beats.")
    if not asset.parts:
        raise RenderError("Switch on at least one part: long video, short or images.")
    root, files = _hyperframes_root(), _slot_files(asset)
    gsap = _gsap_path(root)
    topic = script.get("topic") or asset.title
    base = {"theme": asset.theme if asset.theme in X.THEMES else "light", "topic": topic, "handle": _handle(),
            "brand": _brand()["name"], "logo": ""}
    staged: dict[str, Path] = {}
    if src := files.get("logo"):
        staged[f"logo{src.suffix.lower()}"] = src
        base["logo"] = f"assets/logo{src.suffix.lower()}"
    visuals = []
    for i, b in enumerate(beats):
        imgs = []
        if b["visual"]["type"] in X.SHOT_TYPES and (src := files.get(f"beat-{i}")):
            staged[f"shot-{i}{src.suffix.lower()}"] = src
            imgs = [f"assets/shot-{i}{src.suffix.lower()}"]
        visuals.append(X.parse_visual(b["visual"]["type"], b["visual"]["lines"], imgs))
    outputs, meta = {}, {}
    with tempfile.TemporaryDirectory(prefix="pack-") as tmp:
        job = Path(tmp)
        for part, fmt in (("long", "long"), ("short", "short")):
            if part in asset.parts:
                idx = list(range(len(beats))) if part == "long" else X.short_beats(beats)
                data, meta["voice_used"] = _pack_video(asset, fmt, [beats[i] for i in idx], [visuals[i] for i in idx],
                                                       base, job / part, root, gsap, staged)
                outputs[part] = (data, "mp4")
        if "images" in asset.parts:
            steps = [(beats[i], visuals[i]) for i in X.post_beats(beats)]
            title = asset.title if "*" in asset.title else re.sub(r"(\S+)$", r"*\1*", asset.title.strip())
            scenes = X.post_scenes(title, {**beats[0], "_visual": visuals[0]}, steps, topic)
            n_steps = len(steps) - (1 if steps and (steps[-1][1] or {}).get("type") == "comment" else 0)
            project = X.write_project({**base, "format": "post", "end": len(scenes) * X.SLIDE_S, "scenes": scenes,
                                       "topbar": f"{topic} · {n_steps} steps"}, job / "post", gsap, staged)
            frames = _snapshot(root, project, [k * X.SLIDE_S + X.SLIDE_S - 0.2 for k in range(len(scenes))], job / "slides")
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for k, f in enumerate(frames, 1):
                    zf.writestr(f"slide-{k:02d}.png", f.read_bytes())
            outputs["images"], meta["slides_made"] = (buf.getvalue(), "zip"), len(frames)
    return outputs, meta
