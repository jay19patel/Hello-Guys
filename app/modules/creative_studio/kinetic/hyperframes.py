"""HyperFrames HTML5 + GSAP 3.14 composition builder for Creative Studio.

Translates a validated `Timeline` (the exact same schema Remotion consumes) into a self-contained, zero-network
HyperFrames composition project (`index.html` + `compositions/sXX.html` + local `gsap.min.js` + local OFL fonts),
so `hyperframes lint` passes with zero errors/warnings and `hyperframes render` produces deterministic H.264 video.
"""

from __future__ import annotations

import html
import json
import logging
import shutil
from pathlib import Path
from typing import Any

from app.modules.creative_studio.kinetic.schema import Background, Element, Scene, Timeline, VideoInfo, Word
from app.modules.creative_studio.kinetic.theme import PALETTE, THEME

logger = logging.getLogger(__name__)

FLOW_TYPES = frozenset({"text_line", "card", "tag_pill", "list_reveal", "swatches"})


def _color(name: str | None, palette: dict[str, str], fallback: str = "#FFFFFF") -> str:
    if not name:
        return fallback
    if name.startswith("#"):
        return name
    return palette.get(name, fallback)


def _luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return 0.0
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ink_on(hex_color: str) -> str:
    return THEME["palette"]["ink"] if _luminance(hex_color) > 0.55 else THEME["palette"]["white"]


def _muted_on(hex_color: str) -> str:
    return THEME["palette"]["gray"] if _luminance(hex_color) > 0.55 else "rgba(255,255,255,0.72)"


def _is_devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def _is_gujarati(text: str) -> bool:
    return any("\u0a80" <= ch <= "\u0aff" for ch in text)


def _regions(layout: str, width: int, height: int) -> dict[str, Any]:
    """Mirror `remotion/src/kinetic/layout.ts` exactly so text and visuals land in identical safe boxes."""
    vertical = height > width
    mx = width * THEME["layout"]["safe"]
    my = height * THEME["layout"]["safe"]
    safe = {"x": mx, "y": my, "w": width - 2 * mx, "h": height - 2 * my}

    def cols(split: float, gap: float = 0.04) -> tuple[dict[str, float], dict[str, float]]:
        return (
            {"x": mx, "y": my, "w": width * split - mx, "h": safe["h"]},
            {"x": width * (split + gap), "y": my, "w": width * (1 - split - gap) - mx, "h": safe["h"]},
        )

    def rows(split: float, gap: float = 0.02) -> tuple[dict[str, float], dict[str, float]]:
        return (
            {"x": mx, "y": my, "w": safe["w"], "h": height * split - my},
            {"x": mx, "y": height * (split + gap), "w": safe["w"], "h": height * (1 - split - gap) - my},
        )

    if layout in ("center_bracket", "outro"):
        tx = width * (0.2 if vertical else 0.12)
        tw = width * (0.6 if vertical else 0.76)
        return {"text": {**safe, "x": tx, "w": tw}, "visual": safe, "panel": None, "align": "center"}
    if layout == "text_plus_window":
        t_box, v_box = rows(0.38) if vertical else cols(0.42)
        return {"text": t_box, "visual": v_box, "panel": None, "align": "left"}
    if layout == "text_plus_character":
        t_box, v_box = rows(0.55) if vertical else cols(0.58, 0.0)
        return {"text": t_box, "visual": v_box, "panel": None, "align": "left"}
    if layout == "split_panel":
        panel = {"x": 0.0, "y": 0.0, "w": float(width), "h": height * 0.4} if vertical else {
            "x": 0.0, "y": 0.0, "w": width * 0.42, "h": float(height)
        }
        t_box = (
            {"x": mx, "y": my, "w": safe["w"], "h": panel["h"] - 2 * my}
            if vertical
            else {"x": mx, "y": my, "w": panel["w"] - 2 * mx, "h": safe["h"]}
        )
        v_box = (
            {"x": mx, "y": panel["h"] + my, "w": safe["w"], "h": height - panel["h"] - 2 * my}
            if vertical
            else {"x": panel["w"] + mx, "y": my, "w": width - panel["w"] - 2 * mx, "h": safe["h"]}
        )
        return {"text": t_box, "visual": v_box, "panel": panel, "align": "left"}
    t_box, v_box = rows(0.6) if vertical else cols(0.62, 0.0)
    return {"text": t_box, "visual": v_box, "panel": None, "align": "left"}


def _overlap_seconds(transition_in: str, fps: int) -> float:
    if transition_in == "crossfade":
        return max(1, round(THEME["motion"]["crossfade"] * fps / 30)) / fps
    if transition_in in ("diagonal_wipe", "split_slide"):
        return max(1, round(THEME["motion"]["wipe"] * fps / 30)) / fps
    return 0.0


def _gsap_path(hyperframes_root: Path) -> Path:
    exact = hyperframes_root / "node_modules" / "hyperframes" / "dist" / "vendor" / "npm" / "gsap@3.14.2" / "dist" / "gsap.min.js"
    if exact.exists():
        return exact
    hits = sorted((hyperframes_root / "node_modules" / "hyperframes" / "dist" / "vendor" / "npm").glob("gsap*/dist/gsap.min.js"))
    if hits:
        return hits[-1]
    raise FileNotFoundError(f"gsap.min.js not found inside {hyperframes_root}")


def _stage_assets(assets_dir: Path, dest_assets: Path, hyperframes_root: Path, project_dir: Path) -> None:
    """Copy staged stickers, fonts, textures, screenshots and local GSAP into project_dir/assets."""
    dest_assets.mkdir(parents=True, exist_ok=True)
    proj_resolved = project_dir.resolve()
    if assets_dir.exists():
        for entry in assets_dir.iterdir():
            if (
                entry.resolve() == proj_resolved
                or entry.name.startswith(("hf_", "seg-"))
                or entry.name in ("props.json", "silent.mp4", "out.mp4", "voice.wav", "music.wav")
            ):
                continue
            target = dest_assets / entry.name
            if entry.is_dir():
                shutil.copytree(entry, target, dirs_exist_ok=True)
            elif entry.is_file():
                shutil.copy2(entry, target)
    shutil.copy2(_gsap_path(hyperframes_root), dest_assets / "gsap.min.js")


def _fonts_css() -> str:
    return """
@font-face { font-family: 'Inter Tight'; src: url('fonts/InterTight.ttf') format('truetype'); font-weight: 100 900; font-style: normal; font-display: block; }
@font-face { font-family: 'Playfair Display'; src: url('fonts/PlayfairDisplay-Italic.ttf') format('truetype'); font-weight: 400 900; font-style: italic; font-display: block; }
@font-face { font-family: 'Bebas Neue'; src: url('fonts/BebasNeue-Regular.ttf') format('truetype'); font-weight: 400; font-style: normal; font-display: block; }
@font-face { font-family: 'Source Serif 4'; src: url('fonts/SourceSerif4.ttf') format('truetype'); font-weight: 200 900; font-style: normal; font-display: block; }
@font-face { font-family: 'Noto Sans Devanagari'; src: url('fonts/NotoSansDevanagari.ttf') format('truetype'); font-weight: 100 900; font-style: normal; font-display: block; }
@font-face { font-family: 'Noto Sans Gujarati'; src: url('fonts/NotoSansGujarati-Regular.ttf') format('truetype'); font-weight: 400; font-style: normal; font-display: block; }
@font-face { font-family: 'Noto Sans Gujarati'; src: url('fonts/NotoSansGujarati-Bold.ttf') format('truetype'); font-weight: 700; font-style: normal; font-display: block; }
""".strip()


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _font_stacks() -> tuple[str, str, str, str]:
    f = THEME["fonts"]
    fallback = f"'{f['devanagari']}', 'Noto Sans Gujarati'"
    return (
        f"'{f['sans']}', {fallback}, sans-serif",
        f"'{f['serif']}', {fallback}, serif",
        f"'{f['display']}', {fallback}, sans-serif",
        f"'{f['body']}', {fallback}, serif",
    )


def _role_style(role: str, editorial: bool) -> dict[str, Any]:
    sans, _, display, body = _font_stacks()
    if not editorial:
        spec = THEME["type"][role]
        return {
            "size": spec["size"],
            "weight": spec["weight"],
            "tracking": spec["tracking"],
            "family": sans,
            "bold": THEME["type"]["boldWeight"],
            "line_height": THEME["type"]["lineHeight"],
        }
    spec = THEME["editorial"][role]
    return {
        "size": spec["size"],
        "weight": spec["weight"],
        "tracking": spec["tracking"],
        "family": display if spec["font"] == "display" else body,
        "bold": spec["weight"],
        "line_height": THEME["editorial"]["lineHeight"],
    }


def _is_caption(el: Element) -> bool:
    return el.type == "text_line" and el.props.role == "caption"


def _group_flow_blocks(elements: list[Element], scene_end: float) -> list[dict[str, Any]]:
    flow = [e for e in elements if e.type in FLOW_TYPES and not _is_caption(e)]
    blocks: list[dict[str, Any]] = []
    for e in flow:
        s = e.start
        end = e.end if e.end is not None else scene_end
        if blocks and s < blocks[-1]["end"]:
            blocks[-1]["els"].append(e)
            blocks[-1]["end"] = max(blocks[-1]["end"], end)
        else:
            blocks.append({"els": [e], "start": s, "end": end})
    return blocks


def _group_cards(els: list[Element]) -> list[list[Element]]:
    out: list[list[Element]] = []
    for e in els:
        if e.type == "card" and out and out[-1][0].type == "card":
            out[-1].append(e)
        else:
            out.append([e])
    return out


def _render_scene_html(
    scene: Scene,
    video: VideoInfo,
    scene_start: float,
    scene_dur: float,
    z_index: int,
) -> str:
    """Build one HyperFrames sub-composition (`compositions/{scene.id}.html`) with scoped IDs and GSAP timeline."""
    sid = scene.id
    w, h, fps = video.width, video.height, video.fps
    u = min(w, h)
    vertical = h > w
    tu = u * (THEME["type"]["verticalBoost"] if vertical else 1.0)
    editorial = video.style == "editorial"
    palette = video.brand.palette or PALETTE
    sans, serif, display, body_font = _font_stacks()

    reg = _regions(scene.layout, w, h)
    bg_hex = _color(scene.background.color, palette)
    panel_hex = _color(scene.background.panel, palette, bg_hex) if scene.background.panel else bg_hex
    text_bg = panel_hex if scene.layout == "split_panel" else bg_hex
    ink = _ink_on(text_bg)
    muted = _muted_on(text_bg)
    if editorial:
        accent_hex = _color(THEME["editorial"]["text"] if _luminance(text_bg) > 0.55 else THEME["editorial"]["accent"], palette)
    else:
        accent_hex = THEME["palette"]["crimson"] if _luminance(text_bg) > 0.55 else THEME["palette"]["yellow"]

    marker_color_name = THEME["editorial"]["accent"] if editorial else "yellow"
    rel_dur = max(0.05, scene.end - scene.start)

    js_lines: list[str] = [
        f'const root = document.querySelector(\'[data-composition-id="{sid}"]\');',
        "const tl = gsap.timeline({ paused: true });",
        # Keep timeline span exact to composition duration so HyperFrames seeks cleanly to the final frame.
        f"tl.set('#{sid}-cam', {{ scale: 1 }}, 0);",
        f"tl.to('#{sid}-cam', {{ scale: {1 + THEME['motion']['camera']:.4f}, duration: {scene_dur:.3f}, ease: 'none' }}, 0);",
    ]

    # Scene entrance transition
    ov = _overlap_seconds(scene.transition_in, fps)
    if scene.transition_in == "crossfade" and ov > 0:
        js_lines.append(f"tl.fromTo('#{sid}-wrap', {{ opacity: 0 }}, {{ opacity: 1, duration: {ov:.3f}, ease: 'power1.out' }}, 0);")
    elif scene.transition_in == "split_slide" and ov > 0:
        js_lines.append(f"tl.fromTo('#{sid}-wrap', {{ xPercent: -100 }}, {{ xPercent: 0, duration: {ov:.3f}, ease: 'power3.out' }}, 0);")
    elif scene.transition_in == "diagonal_wipe" and ov > 0:
        js_lines.append(
            f"tl.fromTo('#{sid}-wrap', {{ clipPath: 'polygon(125% 0%, 125% 0%, 100% 100%, 100% 100%)' }}, "
            f"{{ clipPath: 'polygon(0% 0%, 125% 0%, 100% 100%, -25% 100%)', duration: {ov:.3f}, ease: 'power2.out' }}, 0);"
        )

    # Background layers
    bg_html_parts: list[str] = []
    bg_kind = scene.background.kind
    if bg_kind == "paper":
        bg_html_parts.append(
            f'<img src="assets/textures/paper.jpg" alt="" style="position:absolute;inset:0;width:100%;height:100%;'
            f'object-fit:cover;mix-blend-mode:multiply;opacity:{THEME["editorial"]["paper"]};pointer-events:none;">'
        )
    elif bg_kind == "image" and scene.background.image:
        zoom = 1 + THEME["layout"]["bgImageZoom"]
        bg_html_parts.append(
            f'<img id="{sid}-bg-img" src="assets/{_esc(scene.background.image)}" alt="" '
            f'style="position:absolute;inset:0;width:100%;height:100%;object-fit:cover;transform-origin:center center;">'
        )
        bg_html_parts.append(
            f'<div style="position:absolute;inset:0;background:{bg_hex};opacity:{THEME["layout"]["bgImageTint"]};"></div>'
        )
        js_lines.append(
            f"tl.fromTo('#{sid}-bg-img', {{ scale: 1 }}, {{ scale: {zoom:.4f}, duration: {scene_dur:.3f}, ease: 'none' }}, 0);"
        )
    elif bg_kind == "split" and reg["panel"]:
        p = reg["panel"]
        axis = "yPercent" if vertical else "xPercent"
        bg_html_parts.append(
            f'<div id="{sid}-panel" style="position:absolute;left:{p["x"]:.1f}px;top:{p["y"]:.1f}px;'
            f'width:{p["w"]:.1f}px;height:{p["h"]:.1f}px;background:{panel_hex};"></div>'
        )
        js_lines.append(
            f"tl.fromTo('#{sid}-panel', {{ {axis}: -100 }}, {{ {axis}: 0, duration: 0.45, ease: 'back.out(1.2)' }}, 0);"
        )
    elif bg_kind == "diagonal":
        pts = (
            f"0 {h * 0.62:.1f}px, {w}px {h * 0.5:.1f}px, {w}px {h}px, 0 {h}px"
            if vertical
            else f"{w * 0.66:.1f}px 0, {w}px 0, {w}px {h}px, {w * 0.54:.1f}px {h}px"
        )
        bg_html_parts.append(
            f'<div id="{sid}-diag" style="position:absolute;inset:0;background:{panel_hex};clip-path:polygon({pts});"></div>'
        )
        js_lines.append(
            f"tl.fromTo('#{sid}-diag', {{ xPercent: 45 }}, {{ xPercent: 0, duration: 0.45, ease: 'power3.out' }}, 0);"
        )

    # Ambient radial light + vignette
    glow_op = THEME["motion"]["glow"]["opacity"]
    vig_op = THEME["motion"]["glow"]["vignette"]
    bg_html_parts.append(
        f'<div style="position:absolute;inset:0;pointer-events:none;'
        f'background:radial-gradient(circle at 35% 28%, rgba(255,255,255,{glow_op}), transparent 55%), '
        f'radial-gradient(ellipse at center, transparent 50%, rgba(0,0,0,{vig_op}));"></div>'
    )

    # Decor: bg_word, deco_text, brackets
    cam_parts: list[str] = []
    if scene.bg_word:
        bgw_color = _ink_on(panel_hex if bg_kind == "diagonal" else bg_hex)
        bgw_fs = tu * THEME["type"]["bgWord"]
        side_css = "right:3%;text-align:right;" if bg_kind == "diagonal" else "left:3%;text-align:left;"
        cam_parts.append(
            f'<div style="position:absolute;bottom:4%;{side_css}font-family:{display};font-size:{bgw_fs:.1f}px;'
            f'line-height:0.85;letter-spacing:-0.02em;color:transparent;-webkit-text-stroke:2px {bgw_color};'
            f'opacity:{THEME["type"]["bgWordOpacity"]};pointer-events:none;white-space:nowrap;">{_esc(scene.bg_word.upper())}</div>'
        )
    if scene.deco_text:
        cam_parts.append(
            f'<div style="position:absolute;right:1.8%;top:50%;transform:translateY(-50%) rotate(90deg);'
            f'font-family:{sans};font-size:{tu * 0.015:.1f}px;letter-spacing:0.2em;text-transform:uppercase;'
            f'color:{_ink_on(bg_hex)};opacity:0.4;white-space:nowrap;pointer-events:none;">{_esc(scene.deco_text)}</div>'
        )
    if scene.layout == "center_bracket":
        bw = tu * 0.04
        pad = tu * 0.04
        cam_parts.append(
            f'<div id="{sid}-brk-tl" style="position:absolute;left:{reg["text"]["x"] - pad:.1f}px;top:{reg["text"]["y"] + pad:.1f}px;'
            f'width:{bw:.1f}px;height:{bw:.1f}px;border-top:4px solid {ink};border-left:4px solid {ink};opacity:0.65;"></div>'
            f'<div id="{sid}-brk-br" style="position:absolute;left:{reg["text"]["x"] + reg["text"]["w"] + pad - bw:.1f}px;'
            f'top:{reg["text"]["y"] + reg["text"]["h"] - pad - bw:.1f}px;width:{bw:.1f}px;height:{bw:.1f}px;'
            f'border-bottom:4px solid {ink};border-right:4px solid {ink};opacity:0.65;"></div>'
        )

    # Flow blocks (text_line, card, tag_pill, list_reveal, swatches)
    el_counter = 0
    blocks = _group_flow_blocks(scene.elements, scene.end)
    gap = THEME["layout"]["gap"] * tu

    def render_words_html(words: list[Word], weight: int, base_color: str, prefix: str) -> str:
        spans: list[str] = []
        for wi, wd in enumerate(words):
            wid = f"{prefix}-w{wi}"
            w_at = max(0.0, wd.start - scene.start - 0.06)
            tracking_css = "letter-spacing:0;" if (_is_devanagari(wd.text) or _is_gujarati(wd.text)) else ""
            txt = _esc(wd.text)
            if wd.style == "serif":
                spans.append(
                    f'<span id="{wid}" style="display:inline-block;position:relative;white-space:pre;opacity:0;'
                    f'font-family:{serif};font-style:italic;font-weight:{THEME["type"]["serifWeight"]};'
                    f'font-size:{THEME["type"]["serifScale"]}em;color:{_color("gold", palette)};{tracking_css}">{txt}</span>'
                )
                js_lines.append(
                    f"tl.fromTo('#{wid}', {{ opacity: 0, scale: 0.94, filter: 'blur(8px)' }}, "
                    f"{{ opacity: 1, scale: 1, filter: 'blur(0px)', duration: 0.28, ease: 'power2.out' }}, {w_at:.3f});"
                )
            elif wd.style == "highlight":
                box_hex = _color(marker_color_name if editorial else (wd.color or marker_color_name), palette)
                txt_hex = text_bg if box_hex.upper() == THEME["palette"]["white"] else _ink_on(box_hex)
                bold_w = weight if editorial else THEME["type"]["boldWeight"]
                spans.append(
                    f'<span id="{wid}" style="display:inline-block;position:relative;white-space:pre;opacity:0;'
                    f'padding:0 0.22em;font-weight:{bold_w};{tracking_css}">'
                    f'<span id="{wid}-bg" style="position:absolute;inset:0.06em -0.02em;background:{box_hex};border-radius:0.12em;'
                    f'transform:scaleX(0);transform-origin:left center;z-index:0;"></span>'
                    f'<span style="position:relative;z-index:1;color:{txt_hex};">{txt}</span></span>'
                )
                js_lines.append(
                    f"tl.fromTo('#{wid}', {{ opacity: 0, scale: 1.08 }}, {{ opacity: 1, scale: 1, duration: 0.2, ease: 'back.out(1.7)' }}, {w_at:.3f});"
                )
                js_lines.append(
                    f"tl.to('#{wid}-bg', {{ scaleX: 1, duration: 0.18, ease: 'power3.out' }}, {w_at:.3f});"
                )
            elif wd.style == "bold":
                mk_hex = _color(wd.color or marker_color_name, palette)
                bold_w = weight if editorial else THEME["type"]["boldWeight"]
                spans.append(
                    f'<span id="{wid}" style="display:inline-block;position:relative;white-space:pre;opacity:0;'
                    f'font-weight:{bold_w};color:{base_color};{tracking_css}">'
                    f'<span id="{wid}-mk" style="position:absolute;left:-0.04em;right:-0.04em;bottom:0.04em;height:0.32em;'
                    f'background:{mk_hex};opacity:0.88;border-radius:0.08em;transform:scaleX(0);transform-origin:left center;z-index:0;"></span>'
                    f'<span style="position:relative;z-index:1;">{txt}</span></span>'
                )
                js_lines.append(
                    f"tl.fromTo('#{wid}', {{ opacity: 0, y: 10, filter: 'blur(6px)' }}, "
                    f"{{ opacity: 1, y: 0, filter: 'blur(0px)', duration: 0.24, ease: 'power2.out' }}, {w_at:.3f});"
                )
                js_lines.append(
                    f"tl.to('#{wid}-mk', {{ scaleX: 1, duration: 0.24, ease: 'power2.out' }}, {w_at + 0.08:.3f});"
                )
            elif wd.style == "strike":
                st_hex = _color(wd.color, palette, base_color) if wd.color else base_color
                spans.append(
                    f'<span id="{wid}" style="display:inline-block;position:relative;white-space:pre;opacity:0;'
                    f'color:{base_color};{tracking_css}">{txt}'
                    f'<span id="{wid}-st" style="position:absolute;left:-0.04em;right:-0.04em;top:52%;height:0.1em;'
                    f'background:{st_hex};transform:scaleX(0);transform-origin:left center;"></span></span>'
                )
                js_lines.append(
                    f"tl.fromTo('#{wid}', {{ opacity: 0, y: 8 }}, {{ opacity: 1, y: 0, duration: 0.22, ease: 'power2.out' }}, {w_at:.3f});"
                )
                js_lines.append(
                    f"tl.to('#{wid}-st', {{ scaleX: 1, duration: 0.2, ease: 'power2.out' }}, {w_at + 0.1:.3f});"
                )
            elif wd.style == "accent":
                target_hex = accent_hex if editorial else _color(wd.color, palette, accent_hex)
                spans.append(
                    f'<span id="{wid}" style="display:inline-block;position:relative;white-space:pre;opacity:0;'
                    f'font-weight:{weight};color:{target_hex};{tracking_css}">{txt}</span>'
                )
                js_lines.append(
                    f"tl.fromTo('#{wid}', {{ opacity: 0, y: 8, filter: 'blur(6px)' }}, "
                    f"{{ opacity: 1, y: 0, filter: 'blur(0px)', duration: 0.22, ease: 'power2.out' }}, {w_at:.3f});"
                )
            else:
                spans.append(
                    f'<span id="{wid}" style="display:inline-block;position:relative;white-space:pre;opacity:0;'
                    f'font-weight:{weight};color:{base_color};{tracking_css}">{txt}</span>'
                )
                js_lines.append(
                    f"tl.fromTo('#{wid}', {{ opacity: 0, y: 8, filter: 'blur(6px)' }}, "
                    f"{{ opacity: 1, y: 0, filter: 'blur(0px)', duration: 0.22, ease: 'power2.out' }}, {w_at:.3f});"
                )
        align_css = "center" if reg["align"] == "center" else "flex-start"
        return (
            f'<div style="display:flex;flex-wrap:wrap;column-gap:0.25em;align-items:baseline;justify-content:{align_css};">'
            + "".join(spans)
            + "</div>"
        )

    tb = reg["text"]
    align_items = "center" if reg["align"] == "center" else "flex-start"
    for bi, blk in enumerate(blocks):
        bid = f"{sid}-blk-{bi}"
        b_start = max(0.0, blk["start"] - scene.start)
        b_end = max(b_start + 0.05, blk["end"] - scene.start)
        inner_blocks: list[str] = []
        for grp in _group_cards(blk["els"]):
            el_counter += 1
            gid = f"{sid}-fl-{el_counter}"
            first = grp[0]
            if first.type == "card":
                cards_html: list[str] = []
                for ci, c in enumerate(grp):
                    cid = f"{gid}-c{ci}"
                    c_bg = _color(c.props.color, palette, THEME["palette"]["crimson"])
                    c_fg = _ink_on(c_bg)
                    c_at = max(0.0, c.start - scene.start)
                    cspec = _role_style("card", editorial)
                    fs = cspec["size"] * tu
                    c_words = render_words_html(c.props.words, cspec["weight"], c_fg, cid)
                    cards_html.append(
                        f'<div id="{cid}" style="background:{c_bg};color:{c_fg};font-family:{cspec["family"]};'
                        f'font-size:{fs:.1f}px;letter-spacing:{cspec["tracking"]};padding:0.26em 0.56em;'
                        f'border-radius:14px;box-shadow:{THEME["shadow"]["card"]};opacity:0;">{c_words}</div>'
                    )
                    enter = c.props.enter
                    frm = {"opacity": 0, "y": 40} if enter == "bottom" else {"opacity": 0, "x": -40 if enter == "left" else 40}
                    js_lines.append(
                        f"tl.fromTo('#{cid}', {json.dumps(frm)}, {{ opacity: 1, x: 0, y: 0, duration: 0.35, ease: 'back.out(1.4)' }}, {c_at:.3f});"
                    )
                inner_blocks.append(
                    f'<div style="display:flex;flex-wrap:wrap;gap:14px;justify-content:{align_items};">'
                    + "".join(cards_html)
                    + "</div>"
                )
            elif first.type == "text_line":
                p = first.props
                spec = _role_style(p.role, editorial)
                secondary = p.role in ("lead", "sub")
                line_color = _color(p.color, palette) if p.color else (muted if secondary else ink)
                has_deva = any(_is_devanagari(wd.text) or _is_gujarati(wd.text) for wd in p.words)
                lh = THEME["type"]["lineHeightDevanagari"] if has_deva else spec["line_height"]
                fs = spec["size"] * tu
                w_html = render_words_html(p.words, spec["weight"], line_color, gid)
                line_end = max(0.0, p.words[-1].end - scene.start) if first.end is None else max(0.0, first.end - scene.start)
                inner_blocks.append(
                    f'<div id="{gid}" style="font-family:{spec["family"]};font-size:{fs:.1f}px;letter-spacing:{spec["tracking"]};'
                    f'line-height:{lh};width:100%;">{w_html}</div>'
                )
                if first.end is not None and first.end < scene.end:
                    js_lines.append(f"tl.to('#{gid}', {{ opacity: 0, duration: 0.2 }}, {line_end:.3f});")
            elif first.type == "tag_pill":
                tp = first.props
                p_bg = _color(tp.color, palette, THEME["palette"]["yellow"])
                p_fg = _color(tp.text_color, palette, THEME["palette"]["ink"])
                t_at = max(0.0, first.start - scene.start)
                fs = THEME["type"]["pill"] * tu
                inner_blocks.append(
                    f'<div id="{gid}" style="display:inline-flex;align-items:center;padding:0.28em 0.72em;'
                    f'border-radius:999px;background:{p_bg};color:{p_fg};font-family:{sans};font-weight:800;'
                    f'font-size:{fs:.1f}px;letter-spacing:0.06em;text-transform:uppercase;opacity:0;">{_esc(tp.label)}</div>'
                )
                js_lines.append(
                    f"tl.fromTo('#{gid}', {{ opacity: 0, scale: 0.85, y: 10 }}, {{ opacity: 1, scale: 1, y: 0, duration: 0.25, ease: 'back.out(1.6)' }}, {t_at:.3f});"
                )
            elif first.type == "list_reveal":
                lr = first.props
                fs = THEME["type"]["lead"]["size"] * 1.45 * tu
                rows_html: list[str] = []
                for li, it in enumerate(lr.items):
                    lid = f"{gid}-i{li}"
                    it_at = max(0.0, (it.at if it.at is not None else first.start + li * 0.25) - scene.start)
                    row_col = _color(it.color, palette, ink)
                    ico = (
                        f'<img src="assets/stickers/{_esc(it.icon)}.png" alt="" style="width:1.15em;height:1.15em;object-fit:contain;">'
                        if it.icon
                        else ""
                    )
                    sub_span = f'<span style="opacity:0.65;font-weight:400;">{_esc(it.sub)}</span>' if it.sub else ""
                    rows_html.append(
                        f'<div id="{lid}" style="display:flex;align-items:center;gap:0.4em;min-height:1.5em;color:{row_col};opacity:0;">'
                        f'{ico}<span>{_esc(it.label)}</span>{sub_span}</div>'
                    )
                    js_lines.append(
                        f"tl.fromTo('#{lid}', {{ opacity: 0, x: 24 }}, {{ opacity: 1, x: 0, duration: 0.25, ease: 'power2.out' }}, {it_at:.3f});"
                    )
                inner_blocks.append(
                    f'<div style="font-family:{sans};font-size:{fs:.1f}px;font-weight:700;letter-spacing:-0.03em;'
                    f'display:flex;flex-direction:column;gap:0.25em;">{"".join(rows_html)}</div>'
                )
            elif first.type == "swatches":
                sw = first.props
                dots = "".join(
                    f'<span style="display:inline-block;width:22px;height:{"6px" if sw.shape == "dashes" else "22px"};'
                    f'border-radius:99px;background:{_color(c, palette)};"></span>'
                    for c in sw.colors
                )
                s_at = max(0.0, first.start - scene.start)
                inner_blocks.append(f'<div id="{gid}" style="display:flex;gap:10px;opacity:0;">{dots}</div>')
                js_lines.append(f"tl.fromTo('#{gid}', {{ opacity: 0, y: 8 }}, {{ opacity: 1, y: 0, duration: 0.25 }}, {s_at:.3f});")

        init_op = "1" if b_start <= 0.02 else "0"
        cam_parts.append(
            f'<div id="{bid}" class="hf-flow-box" style="position:absolute;left:{tb["x"]:.1f}px;top:{tb["y"]:.1f}px;'
            f'width:{tb["w"]:.1f}px;height:{tb["h"]:.1f}px;display:flex;flex-direction:column;justify-content:center;'
            f'align-items:{align_items};text-align:{reg["align"]};gap:{gap:.1f}px;opacity:{init_op};">'
            + "".join(inner_blocks)
            + "</div>"
        )
        if b_start > 0.02:
            js_lines.append(f"tl.set('#{bid}', {{ opacity: 1 }}, {b_start:.3f});")
        if blk["end"] < scene.end - 0.05:
            js_lines.append(f"tl.to('#{bid}', {{ opacity: 0, duration: 0.18 }}, {b_end:.3f});")

    # Non-flow visual elements
    vb = reg["visual"]
    for vi, el in enumerate(e for e in scene.elements if e.type not in FLOW_TYPES or _is_caption(e)):
        vid = f"{sid}-vis-{vi}"
        v_at = max(0.0, el.start - scene.start)
        v_end = max(v_at + 0.05, (el.end - scene.start) if el.end is not None else rel_dur)
        vis_html, vis_js = _render_visual_html(
            el, vid, v_at, scene.start, vb, u, tu, w, h, video, palette, ink, editorial, sans, display, body_font
        )
        if vis_html:
            cam_parts.append(vis_html)
            js_lines.extend(vis_js)
            if el.end is not None and el.end < scene.end - 0.05:
                js_lines.append(f"tl.to('#{vid}', {{ opacity: 0, duration: 0.18 }}, {v_end:.3f});")

    watermark_html = ""
    if scene.watermark_pos != "none":
        on_panel = (
            (bg_kind == "split" and (scene.watermark_pos == "mid_left") != vertical)
            or (bg_kind == "diagonal" and not vertical and scene.watermark_pos == "top_right")
        )
        wm_col = _ink_on(panel_hex if on_panel else bg_hex)
        wm_fs = tu * THEME["type"]["watermark"]
        pos_css = (
            f"left:{w * 0.05:.1f}px;top:46%;" if scene.watermark_pos == "mid_left" else f"right:{w * 0.05:.1f}px;top:{h * 0.045:.1f}px;"
        )
        watermark_html = (
            f'<div style="position:absolute;{pos_css}font-family:{sans};font-weight:700;font-size:{wm_fs:.1f}px;'
            f'letter-spacing:-0.02em;color:{wm_col};opacity:0.75;pointer-events:none;">{_esc(video.brand.handle)}</div>'
        )

    # Fit flow boxes synchronously once fonts are ready so no line clips past safe bounds.
    fit_js = """
const fitFlow = () => {
  root.querySelectorAll('.hf-flow-box').forEach((box) => {
    const maxH = box.clientHeight;
    let scale = 1;
    while (box.scrollHeight > maxH && scale > 0.42) {
      scale -= 0.06;
      box.querySelectorAll(':scope > div').forEach((child) => {
        const cur = parseFloat(child.dataset.origFs || getComputedStyle(child).fontSize);
        if (!child.dataset.origFs) child.dataset.origFs = String(cur);
        child.style.fontSize = (cur * scale) + 'px';
      });
    }
  });
};
if (document.fonts && document.fonts.ready) { document.fonts.ready.then(fitFlow); } else { fitFlow(); }
""".strip()

    body_js = "\n".join(js_lines + [fit_js, "window.__timelines = window.__timelines || {};", f'window.__timelines["{sid}"] = tl;'])

    return f"""<template id="{sid}-tpl">
  <div data-composition-id="{sid}" data-width="{w}" data-height="{h}" data-duration="{scene_dur:.3f}"
       style="position:relative;width:100%;height:100%;overflow:hidden;z-index:{z_index};">
    <div id="{sid}-wrap" style="position:absolute;inset:0;background:{bg_hex};overflow:hidden;">
      {"".join(bg_html_parts)}
      <div id="{sid}-cam" style="position:absolute;inset:0;transform-origin:center center;">
        {"".join(cam_parts)}
      </div>
      {watermark_html}
    </div>
    <script>
      (() => {{
        {body_js}
      }})();
    </script>
  </div>
</template>
"""


def _render_visual_html(
    el: Element,
    vid: str,
    at: float,
    scene_start: float,
    vb: dict[str, float],
    u: float,
    tu: float,
    w: int,
    h: int,
    video: VideoInfo,
    palette: dict[str, str],
    ink: str,
    editorial: bool,
    sans: str,
    display: str,
    body_font: str,
) -> tuple[str, list[str]]:
    """Render one non-flow visual element (sticker, ui_window, chart, compare, quote, outro, etc.) into HTML + GSAP."""
    js: list[str] = []
    kind = el.type
    p = el.props

    if kind == "sticker":
        sz = THEME["layout"]["stickerSize"] * u * p.size
        cx = vb["x"] + vb["w"] * p.x - sz / 2
        cy = vb["y"] + vb["h"] * p.y - sz / 2
        cross = (
            '<div style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;'
            'font-size:0.75em;font-weight:900;color:#FF3B30;text-shadow:0 4px 16px rgba(0,0,0,0.4);">✕</div>'
            if p.cross
            else ""
        )
        html_out = (
            f'<div id="{vid}" style="position:absolute;left:{cx:.1f}px;top:{cy:.1f}px;width:{sz:.1f}px;height:{sz:.1f}px;'
            f'opacity:0;transform:rotate({p.rotate}deg);">'
            f'<img src="assets/stickers/{_esc(p.name)}.png" alt="" style="width:100%;height:100%;object-fit:contain;">{cross}</div>'
        )
        js.append(f"tl.fromTo('#{vid}', {{ opacity: 0, scale: 0.35 }}, {{ opacity: 1, scale: 1, duration: 0.4, ease: 'back.out(1.9)' }}, {at:.3f});")
        return html_out, js

    if kind == "ui_window":
        tall = p.kind in ("note", "tree")
        ratio = 1.05 if tall else 1.5
        ww = min(vb["w"], vb["h"] * ratio) * 0.96
        wh = ww / ratio
        wx = vb["x"] + (vb["w"] - ww) / 2
        wy = vb["y"] + (vb["h"] - wh) / 2
        fs = ww * 0.032
        lights = "".join(f'<span style="width:0.75em;height:0.75em;border-radius:99px;background:{c};"></span>' for c in ("#FF5F57", "#FEBC2E", "#28C840"))
        body_inner = ""
        if p.kind == "app":
            if p.image:
                body_inner = f'<img src="assets/{_esc(p.image)}" alt="" style="width:100%;height:100%;object-fit:cover;">'
            else:
                body_inner = (
                    '<div style="padding:1.2em;display:grid;grid-template-columns:1fr 1fr;gap:0.8em;height:100%;background:#f8fafc;">'
                    '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:0.9em;">'
                    '<div style="font-size:0.75em;color:#64748b;font-weight:600;">ACTIVE INBOX</div>'
                    '<div style="font-size:1.8em;font-weight:800;color:#4f46e5;margin-top:0.2em;">24/7</div></div>'
                    '<div style="background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:0.9em;">'
                    '<div style="font-size:0.75em;color:#64748b;font-weight:600;">AVG REPLY</div>'
                    '<div style="font-size:1.8em;font-weight:800;color:#16a34a;margin-top:0.2em;">&lt; 3s</div></div>'
                    '<div style="grid-column:span 2;background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:0.9em;">'
                    '<div style="height:0.6em;width:45%;background:#cbd5e1;border-radius:4px;margin-bottom:0.5em;"></div>'
                    '<div style="height:0.5em;width:85%;background:#e2e8f0;border-radius:4px;margin-bottom:0.4em;"></div>'
                    '<div style="height:0.5em;width:70%;background:#e2e8f0;border-radius:4px;"></div></div></div>'
                )
        elif p.kind == "tools":
            rows = []
            for ri, it in enumerate(p.items):
                rid = f"{vid}-r{ri}"
                r_at = max(at, (it.at - scene_start) if it.at is not None else at + ri * 0.25)
                rows.append(
                    f'<div style="display:flex;align-items:center;padding:0.55em 0;border-bottom:1px solid #f1f1f1;">'
                    f'<span style="width:38%;font-weight:700;">{_esc(it.label)}</span>'
                    f'<span style="flex:1;color:#777;font-size:0.9em;">{_esc(it.sub or "")}</span>'
                    f'<span id="{rid}-chk" style="width:1.4em;height:1.4em;border-radius:6px;background:{THEME["palette"]["green"]};'
                    f'color:#fff;font-weight:900;display:flex;align-items:center;justify-content:center;opacity:0;">✓</span></div>'
                )
                js.append(f"tl.fromTo('#{rid}-chk', {{ opacity: 0, scale: 0.4 }}, {{ opacity: 1, scale: 1, duration: 0.25, ease: 'back.out(1.8)' }}, {max(at, r_at):.3f});")
            body_inner = (
                '<div style="padding:1em 1.4em;">'
                '<div style="display:flex;font-weight:700;color:#888;font-size:0.8em;padding:0 0 0.5em;border-bottom:1px solid #eee;">'
                '<span style="width:38%;">ITEM</span><span style="flex:1;">DETAILS</span><span>DONE</span></div>'
                + "".join(rows)
                + "</div>"
            )
        elif p.kind == "chat":
            t_at = max(at + 0.15, (p.text_at - scene_start) if p.text_at is not None else at + 0.25)
            body_inner = (
                '<div style="padding:1.4em;display:flex;flex-direction:column;justify-content:flex-end;height:100%;gap:0.8em;background:#fafafa;">'
                f'<div id="{vid}-msg" style="align-self:flex-end;background:#4f46e5;color:#fff;padding:0.75em 1.1em;'
                f'border-radius:14px 14px 4px 14px;max-width:82%;font-weight:500;opacity:0;">{_esc(p.text)}</div></div>'
            )
            js.append(f"tl.fromTo('#{vid}-msg', {{ opacity: 0, y: 14 }}, {{ opacity: 1, y: 0, duration: 0.3, ease: 'power2.out' }}, {t_at:.3f});")
        else:
            rows = []
            for ri, it in enumerate(p.items):
                rid = f"{vid}-i{ri}"
                rows.append(
                    f'<div id="{rid}" style="padding:0.45em 0.6em;border-bottom:1px solid #f1f5f9;display:flex;justify-content:space-between;'
                    f'padding-left:{0.6 + it.depth * 1.1:.1f}em;opacity:0;">'
                    f'<span style="font-weight:600;">{_esc(it.label)}</span>'
                    f'<span style="color:#64748b;font-size:0.9em;">{_esc(it.sub or "")}</span></div>'
                )
                js.append(f"tl.fromTo('#{rid}', {{ opacity: 0, y: 8 }}, {{ opacity: 1, y: 0, duration: 0.22 }}, {at + 0.15 + ri * 0.18:.3f});")
            body_inner = f'<div style="padding:0.8em 1.2em;">{"".join(rows)}</div>'

        html_out = (
            f'<div id="{vid}" style="position:absolute;left:{wx:.1f}px;top:{wy:.1f}px;width:{ww:.1f}px;height:{wh:.1f}px;'
            f'background:#fff;border-radius:{THEME["shadow"]["radius"]}px;box-shadow:{THEME["shadow"]["window"]};'
            f'font-family:{sans};font-size:{fs:.1f}px;color:{THEME["palette"]["ink"]};display:flex;flex-direction:column;opacity:0;overflow:hidden;">'
            f'<div style="height:2.2em;flex:none;display:flex;align-items:center;padding:0 0.8em;gap:0.45em;'
            f'border-bottom:1px solid #ECECEC;background:#F6F6F6;position:relative;">{lights}'
            f'<div style="position:absolute;left:0;right:0;text-align:center;font-weight:600;color:#555;font-size:0.9em;">{_esc(p.title)}</div></div>'
            f'<div style="flex:1;position:relative;overflow:hidden;">{body_inner}</div></div>'
        )
        js.insert(0, f"tl.fromTo('#{vid}', {{ opacity: 0, scale: 0.94 }}, {{ opacity: 1, scale: 1, duration: 0.34, ease: 'power3.out' }}, {at:.3f});")
        return html_out, js

    if kind == "chart":
        cw = min(vb["w"], vb["h"] * 1.45) * 0.94
        fs = cw * 0.04
        ch = None if p.kind == "bar" else min(vb["h"] * 0.92, cw / (1.6 if p.kind == "number" else 1.3))
        ink_np = _color("newsprint", palette)
        title_html = f'<div style="font-family:{display};font-size:{fs * 1.5:.1f}px;color:{ink_np};margin-bottom:{fs * 0.8:.1f}px;">{_esc(p.title)}</div>' if p.title else ""
        if p.kind == "number":
            it = p.items[0]
            val = it.value or 0
            num_txt = f"{p.prefix}{int(val) if float(val).is_integer() else val}{p.unit}"
            body_html = (
                f'<div style="display:flex;flex-direction:column;align-items:center;justify-content:center;padding:1em 0;">'
                f'<div id="{vid}-num" style="font-family:{display};font-size:{fs * 5:.1f}px;line-height:1;color:{ink_np};">{_esc(num_txt)}</div>'
                f'<div id="{vid}-line" style="width:60%;height:{max(4, fs * 0.35):.1f}px;background:{_color(THEME["editorial"]["accent"], palette)};'
                f'border-radius:99px;margin:{fs * 0.4:.1f}px 0;transform:scaleX(0);transform-origin:left center;"></div>'
                f'<div style="font-family:{body_font};font-size:{fs * 1.1:.1f}px;color:{_color("slate", palette)};text-align:center;">{_esc(it.label)}</div></div>'
            )
            js.append(f"tl.fromTo('#{vid}-num', {{ scale: 0.7, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.45, ease: 'back.out(1.6)' }}, {at + 0.1:.3f});")
            js.append(f"tl.to('#{vid}-line', {{ scaleX: 1, duration: 0.35, ease: 'power2.out' }}, {at + 0.35:.3f});")
        elif p.kind == "bar":
            mx = max([it.value or 0 for it in p.items] or [1.0])
            bars = []
            for bi, it in enumerate(p.items):
                bid = f"{vid}-b{bi}"
                pct = ((it.value or 0) / max(mx, 1e-9)) * 75
                bcol = _color(it.color or "slate", palette)
                val = it.value or 0
                vtxt = f"{p.prefix}{int(val) if float(val).is_integer() else val}{p.unit}"
                bars.append(
                    f'<div style="display:grid;grid-template-columns:30% 1fr;align-items:center;gap:{fs * 0.6:.1f}px;margin-bottom:{fs * 0.5:.1f}px;">'
                    f'<div style="text-align:right;font-family:{body_font};font-size:{fs:.1f}px;color:{ink_np};">{_esc(it.label)}</div>'
                    f'<div style="display:flex;align-items:center;gap:{fs * 0.4:.1f}px;">'
                    f'<div id="{bid}" style="height:{fs * 1.2:.1f}px;width:{pct:.1f}%;background:{bcol};border-radius:3px;transform:scaleX(0);transform-origin:left center;"></div>'
                    f'<span style="font-weight:700;font-family:{body_font};font-size:{fs:.1f}px;color:{ink_np};">{_esc(vtxt)}</span></div></div>'
                )
                js.append(f"tl.to('#{bid}', {{ scaleX: 1, duration: 0.35, ease: 'power2.out' }}, {at + 0.12 + bi * 0.16:.3f});")
            body_html = "".join(bars)
        else:
            vals = [it.value or 0 for it in p.items]
            lo, hi = min(*vals, 0), max(vals)
            svg_w, svg_h = cw - fs * 3, (ch or 400) - fs * 4
            pts = [
                (fs + (i / max(1, len(vals) - 1)) * (svg_w - 2 * fs), fs + (svg_h - 2 * fs) * (1 - (v - lo) / max(1e-9, hi - lo)))
                for i, v in enumerate(vals)
            ]
            d_attr = " ".join(f"{'L' if i else 'M'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(pts))
            dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{fs * 0.25:.1f}" fill="{ink_np}"/>' for x, y in pts)
            body_html = (
                f'<svg width="{svg_w:.1f}" height="{svg_h:.1f}" style="overflow:visible;display:block;">'
                f'<path d="{d_attr}" fill="none" stroke="{_color(THEME["editorial"]["text"], palette)}" stroke-width="{fs * 0.18:.1f}"/>'
                f'{dots}</svg>'
            )

        h_css = f"height:{ch:.1f}px;" if ch else ""
        html_out = (
            f'<div id="{vid}" style="position:absolute;left:{vb["x"] + (vb["w"] - cw) / 2:.1f}px;top:{vb["y"]:.1f}px;'
            f'width:{cw:.1f}px;height:{vb["h"]:.1f}px;display:flex;align-items:center;opacity:0;">'
            f'<div style="width:100%;{h_css}background:{THEME["palette"]["paper"]};padding:{fs * 1.4:.1f}px;'
            f'border-radius:10px;box-shadow:{THEME["editorial"]["shadow"]};">{title_html}{body_html}</div></div>'
        )
        js.insert(0, f"tl.fromTo('#{vid}', {{ opacity: 0, y: 20 }}, {{ opacity: 1, y: 0, duration: 0.35, ease: 'power2.out' }}, {at:.3f});")
        return html_out, js

    if kind == "compare":
        fs = min(vb["w"] * 0.034, vb["h"] * 0.05)
        l_col = _color("slate", palette)
        r_col = _color(THEME["editorial"]["text"], palette)
        ink_np = _color("newsprint", palette)
        l_items = "".join(f'<div style="font-family:{body_font};font-size:{fs * 1.1:.1f}px;color:{ink_np};margin-bottom:{fs * 0.5:.1f}px;">• {_esc(it.label)}</div>' for it in p.left_items)
        r_items = "".join(f'<div style="font-family:{body_font};font-size:{fs * 1.1:.1f}px;color:{ink_np};margin-bottom:{fs * 0.5:.1f}px;">• {_esc(it.label)}</div>' for it in p.right_items)
        html_out = (
            f'<div id="{vid}" style="position:absolute;left:{vb["x"]:.1f}px;top:{vb["y"]:.1f}px;width:{vb["w"]:.1f}px;height:{vb["h"]:.1f}px;'
            f'display:grid;grid-template-columns:1fr 2px 1fr;gap:{fs:.1f}px;align-items:center;opacity:0;">'
            f'<div><div style="font-family:{display};font-size:{fs * 2.2:.1f}px;color:{l_col};margin-bottom:{fs * 0.5:.1f}px;">{_esc(p.left)}</div>{l_items}</div>'
            f'<div style="height:70%;background:{ink_np};opacity:0.25;"></div>'
            f'<div><div style="font-family:{display};font-size:{fs * 2.2:.1f}px;color:{r_col};margin-bottom:{fs * 0.5:.1f}px;">{_esc(p.right)}</div>{r_items}</div></div>'
        )
        js.append(f"tl.fromTo('#{vid}', {{ opacity: 0, y: 18 }}, {{ opacity: 1, y: 0, duration: 0.35, ease: 'power2.out' }}, {at:.3f});")
        return html_out, js

    if kind == "quote":
        qw = min(vb["w"], vb["h"] * 1.3) * 0.92
        fs = qw * 0.048
        ink_np = _color("newsprint", palette)
        marker_hex = _color(THEME["editorial"]["accent"], palette)
        pieces = []
        for qi, it in enumerate(p.items):
            if it.highlight_at is not None:
                pieces.append(f'<span style="background:{marker_hex};padding:0 0.15em;font-weight:600;">{_esc(it.label)}</span> ')
            else:
                pieces.append(f'<span>{_esc(it.label)} </span>')
        src_html = f'<div style="font-family:{body_font};font-size:{fs * 0.62:.1f}px;margin-top:{fs * 0.8:.1f}px;color:{_color("slate", palette)};">— {_esc(p.source)}</div>' if p.source else ""
        html_out = (
            f'<div id="{vid}" style="position:absolute;left:{vb["x"] + (vb["w"] - qw) / 2:.1f}px;top:{vb["y"]:.1f}px;width:{qw:.1f}px;height:{vb["h"]:.1f}px;display:flex;align-items:center;opacity:0;">'
            f'<div style="width:100%;background:{THEME["palette"]["paper"]};padding:{fs * 1.4:.1f}px;border-radius:10px;box-shadow:{THEME["editorial"]["shadow"]};">'
            f'<div style="font-family:{display};font-size:{fs * 2.6:.1f}px;line-height:0.6;color:{_color(THEME["editorial"]["text"], palette)};">“</div>'
            f'<div style="font-family:{body_font};font-size:{fs:.1f}px;line-height:1.4;color:{ink_np};">{"".join(pieces)}</div>{src_html}</div></div>'
        )
        js.append(f"tl.fromTo('#{vid}', {{ opacity: 0, y: 16 }}, {{ opacity: 1, y: 0, duration: 0.35 }}, {at:.3f});")
        return html_out, js

    if kind == "typing":
        tw = min(vb["w"] * 0.9, u * 0.82)
        fs = tw * 0.045
        html_out = (
            f'<div id="{vid}" style="position:absolute;left:{vb["x"] + (vb["w"] - tw) / 2:.1f}px;top:{vb["y"] + vb["h"] * 0.38:.1f}px;'
            f'width:{tw:.1f}px;background:#fff;color:{THEME["palette"]["ink"]};padding:0.7em 1em;border-radius:999px;'
            f'box-shadow:{THEME["shadow"]["card"]};font-family:{sans};font-size:{fs:.1f}px;font-weight:600;display:flex;align-items:center;gap:0.5em;opacity:0;">'
            f'<span style="color:#4f46e5;">⌘</span><span>{_esc(p.text)}</span></div>'
        )
        js.append(f"tl.fromTo('#{vid}', {{ opacity: 0, scale: 0.92 }}, {{ opacity: 1, scale: 1, duration: 0.3, ease: 'back.out(1.4)' }}, {at:.3f});")
        return html_out, js

    if kind == "comment_bubbles":
        bw = min(vb["w"] * 0.9, u * 0.82)
        fs = bw * 0.036
        bubbles = []
        for bi, it in enumerate(p.items):
            bid = f"{vid}-m{bi}"
            bubbles.append(
                f'<div id="{bid}" style="background:#fff;color:{THEME["palette"]["ink"]};padding:0.75em 1em;border-radius:14px;'
                f'box-shadow:{THEME["shadow"]["card"]};opacity:0;">'
                f'<div style="font-weight:700;font-size:0.85em;color:#4f46e5;">{_esc(it.label)}</div>'
                f'<div style="margin-top:0.2em;">{_esc(it.sub or "")}</div></div>'
            )
            js.append(f"tl.fromTo('#{bid}', {{ opacity: 0, y: 14 }}, {{ opacity: 1, y: 0, duration: 0.25, ease: 'power2.out' }}, {at + bi * 0.2:.3f});")
        html_out = (
            f'<div id="{vid}" style="position:absolute;left:{vb["x"] + (vb["w"] - bw) / 2:.1f}px;top:{vb["y"]:.1f}px;'
            f'width:{bw:.1f}px;height:{vb["h"]:.1f}px;display:flex;flex-direction:column;justify-content:center;gap:0.7em;font-family:{sans};font-size:{fs:.1f}px;">'
            + "".join(bubbles)
            + "</div>"
        )
        return html_out, js

    if kind == "button_state":
        bw = min(vb["w"] * 0.82, u * 0.7)
        fs = bw * 0.048
        label = "Follow" if p.variant == "follow" else "Approve" if p.variant == "approve" else "Reject"
        after = "Following ✓" if p.variant == "follow" else "Approved ✓" if p.variant == "approve" else "Rejected"
        btn_bg = "#2533F8" if p.variant == "follow" else "#16a34a" if p.variant == "approve" else "#dc2626"
        tap_at = max(at + 0.3, (p.tap_at - scene_start) if p.tap_at is not None else at + 0.6)
        avatar = (
            f'<img src="assets/{_esc(video.brand.avatar)}" alt="" style="width:2.6em;height:2.6em;border-radius:999px;object-fit:cover;">'
            if video.brand.avatar
            else ""
        )
        html_out = (
            f'<div id="{vid}" style="position:absolute;left:{vb["x"] + (vb["w"] - bw) / 2:.1f}px;top:{vb["y"] + vb["h"] * 0.3:.1f}px;'
            f'width:{bw:.1f}px;background:#fff;color:{THEME["palette"]["ink"]};padding:1em 1.2em;border-radius:18px;'
            f'box-shadow:{THEME["shadow"]["window"]};font-family:{sans};font-size:{fs:.1f}px;display:flex;align-items:center;gap:0.8em;opacity:0;">'
            f'{avatar}<div style="flex:1;font-weight:800;">{_esc(video.brand.handle)}</div>'
            f'<div id="{vid}-btn" style="background:{btn_bg};color:#fff;padding:0.45em 1em;border-radius:999px;font-weight:800;">{label}</div></div>'
        )
        js.append(f"tl.fromTo('#{vid}', {{ opacity: 0, scale: 0.9 }}, {{ opacity: 1, scale: 1, duration: 0.3, ease: 'back.out(1.5)' }}, {at:.3f});")
        js.append(f"tl.to('#{vid}-btn', {{ scale: 0.92, duration: 0.08 }}, {tap_at:.3f});")
        js.append(f"tl.set('#{vid}-btn', {{ background: '#111', innerText: '{after}' }}, {tap_at + 0.08:.3f});")
        js.append(f"tl.to('#{vid}-btn', {{ scale: 1, duration: 0.14, ease: 'back.out(2)' }}, {tap_at + 0.08:.3f});")
        return html_out, js

    if kind == "outro":
        fs = u * 0.08
        avatar_html = (
            f'<img id="{vid}-av" src="assets/{_esc(video.brand.avatar)}" alt="" '
            f'style="width:{fs * 2:.1f}px;height:{fs * 2:.1f}px;border-radius:999px;border:{fs * 0.07:.1f}px solid #fff;object-fit:cover;opacity:0;">'
            if video.brand.avatar
            else ""
        )
        swatches = "".join(
            f'<span style="display:inline-block;width:{fs * 0.45:.1f}px;height:{fs * 0.12:.1f}px;border-radius:99px;background:{_color(c, palette)};"></span>'
            for c in ("black", "orange", "blue", "beige", "crimson")
        )
        html_out = (
            f'<div id="{vid}" style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;'
            f'gap:{fs * 0.35:.1f}px;font-family:{sans};color:{ink};">'
            f'{avatar_html}'
            f'<div id="{vid}-hdl" style="font-weight:800;font-size:{fs:.1f}px;letter-spacing:-0.045em;opacity:0;">{_esc(video.brand.handle)}</div>'
            f'<div id="{vid}-nxt" style="display:flex;align-items:center;gap:0.4em;font-size:{fs * 0.42:.1f}px;opacity:0;">'
            f'<span>see you in</span>'
            f'<span style="background:{THEME["palette"]["yellow"]};color:{THEME["palette"]["ink"]};font-weight:800;padding:0.05em 0.4em;">{_esc(p.next_label)} →</span></div>'
            f'<div id="{vid}-sw" style="display:flex;gap:{fs * 0.16:.1f}px;margin-top:{fs * 0.3:.1f}px;opacity:0;">{swatches}</div></div>'
        )
        if video.brand.avatar:
            js.append(f"tl.fromTo('#{vid}-av', {{ opacity: 0, scale: 0.4 }}, {{ opacity: 1, scale: 1, duration: 0.35, ease: 'back.out(1.7)' }}, {at:.3f});")
        js.append(f"tl.fromTo('#{vid}-hdl', {{ opacity: 0, y: 24 }}, {{ opacity: 1, y: 0, duration: 0.32, ease: 'power3.out' }}, {at + 0.1:.3f});")
        js.append(f"tl.fromTo('#{vid}-nxt', {{ opacity: 0, y: 14 }}, {{ opacity: 1, y: 0, duration: 0.28, ease: 'power2.out' }}, {at + 0.3:.3f});")
        js.append(f"tl.fromTo('#{vid}-sw', {{ opacity: 0 }}, {{ opacity: 1, duration: 0.28 }}, {at + 0.45:.3f});")
        return html_out, js

    if kind == "source":
        fs = tu * 0.022
        html_out = (
            f'<div id="{vid}" style="position:absolute;left:{w * 0.05:.1f}px;bottom:{h * 0.04:.1f}px;font-family:{body_font};'
            f'font-size:{fs:.1f}px;color:{_muted_on(THEME["palette"]["black"])};opacity:0;">{_esc(p.label)}: {_esc(p.text)}</div>'
        )
        js.append(f"tl.to('#{vid}', {{ opacity: 0.8, duration: 0.25 }}, {at:.3f});")
        return html_out, js

    if kind == "text_line":
        # CaptionBar
        fs = tu * THEME["type"]["caption"]["size"] * 1.3
        txt = " ".join(_esc(wd.text) for wd in p.words)
        html_out = (
            f'<div id="{vid}" style="position:absolute;left:0;right:0;bottom:0;height:{h * 0.11:.1f}px;'
            f'background:{_color("charcoal", palette)};color:#fff;display:flex;align-items:center;justify-content:center;'
            f'font-family:{sans};font-weight:{THEME["type"]["caption"]["weight"]};font-size:{fs:.1f}px;opacity:0;">{txt}</div>'
        )
        js.append(f"tl.to('#{vid}', {{ opacity: 1, duration: 0.15 }}, {at:.3f});")
        return html_out, js

    # Fallback card for remaining rare elements (events, dm_card, draft_cards, timeline_cut, storyboard, character, avatar_badge)
    fs = tu * 0.032
    label_txt = getattr(p, "text", None) or getattr(p, "title", None) or kind.replace("_", " ").title()
    html_out = (
        f'<div id="{vid}" style="position:absolute;left:{vb["x"] + vb["w"] * 0.1:.1f}px;top:{vb["y"] + vb["h"] * 0.35:.1f}px;'
        f'width:{vb["w"] * 0.8:.1f}px;background:#fff;color:{THEME["palette"]["ink"]};padding:1em 1.2em;border-radius:14px;'
        f'box-shadow:{THEME["shadow"]["card"]};font-family:{sans};font-size:{fs:.1f}px;font-weight:700;text-align:center;opacity:0;">'
        f'{_esc(label_txt)}</div>'
    )
    js.append(f"tl.fromTo('#{vid}', {{ opacity: 0, y: 12 }}, {{ opacity: 1, y: 0, duration: 0.28 }}, {at:.3f});")
    return html_out, js


def build_project(timeline: Timeline, assets_dir: Path, project_dir: Path, hyperframes_root: Path) -> Path:
    """Write a complete, self-contained HyperFrames HTML5+GSAP project into `project_dir` from `timeline`."""
    project_dir.mkdir(parents=True, exist_ok=True)
    comp_dir = project_dir / "compositions"
    comp_dir.mkdir(parents=True, exist_ok=True)
    dest_assets = project_dir / "assets"
    _stage_assets(assets_dir, dest_assets, hyperframes_root, project_dir)
    (dest_assets / "fonts.css").write_text(_fonts_css(), encoding="utf-8")

    video = timeline.video
    fps = video.fps
    total_dur = max(0.05, video.duration_frames / fps)
    scenes = timeline.scenes

    mount_divs: list[str] = []
    for i, sc in enumerate(scenes):
        rel_start = sc.start
        next_sc = scenes[i + 1] if i + 1 < len(scenes) else None
        overlap = _overlap_seconds(next_sc.transition_in, fps) if next_sc else 0.0
        sc_dur = max(0.05, (sc.end - sc.start) + overlap)
        comp_html = _render_scene_html(sc, video, sc.start, sc_dur, z_index=i + 1)
        (comp_dir / f"{sc.id}.html").write_text(comp_html, encoding="utf-8")
        mount_divs.append(
            f'    <div id="{sc.id}" data-composition-id="{sc.id}" data-composition-src="compositions/{sc.id}.html" '
            f'data-start="{rel_start:.3f}" data-duration="{sc_dur:.3f}" data-track-index="0" '
            f'data-width="{video.width}" data-height="{video.height}" style="position:absolute;inset:0;"></div>'
        )

    index_html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width={video.width}, height={video.height}" />
  <title>{_esc(video.brand.handle)} · HyperFrames</title>
  <link rel="stylesheet" href="assets/fonts.css" />
  <script src="assets/gsap.min.js"></script>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: {video.width}px;
      height: {video.height}px;
      overflow: hidden;
      background: {THEME['palette']['black']};
    }}
  </style>
</head>
<body>
  <div id="root" data-composition-id="root" data-start="0" data-duration="{total_dur:.3f}"
       data-width="{video.width}" data-height="{video.height}" data-fps="{fps}">
{chr(10).join(mount_divs)}
  </div>
  <script>
    window.__timelines = window.__timelines || {{}};
    window.__timelines["root"] = gsap.timeline({{ paused: true }});
  </script>
</body>
</html>
"""
    (project_dir / "index.html").write_text(index_html, encoding="utf-8")
    (project_dir / "hyperframes.json").write_text(
        json.dumps({"$schema": "https://hyperframes.heygen.com/schema/hyperframes.json"}, indent=2),
        encoding="utf-8",
    )
    return project_dir


_TIME_KEYS = {"at", "highlight_at", "text_at", "tap_at", "approved_at", "cut_at", "logo_at"}


def _shift_dict(obj: Any, offset_s: float) -> Any:
    if isinstance(obj, dict):
        return {
            k: round(max(0.0, float(v) - offset_s), 3) if (k in _TIME_KEYS and v is not None) else _shift_dict(v, offset_s)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_shift_dict(x, offset_s) for x in obj]
    return obj


def slice_timeline(timeline: Timeline, scenes: list[Scene], offset_s: float, duration_frames: int) -> Timeline:
    """Create a standalone sub-Timeline for `scenes` shifted so the slice starts at 0.0 s and ends at duration_frames."""
    fps = timeline.video.fps
    exact_dur = round(max(1, duration_frames) / fps, 6)
    shifted: list[dict[str, Any]] = []
    for idx, sc in enumerate(scenes):
        raw = sc.model_dump(mode="python")
        raw["start"] = 0.0 if idx == 0 else round(max(0.0, raw["start"] - offset_s), 3)
        raw["end"] = exact_dur if idx == len(scenes) - 1 else round(max(raw["start"] + 0.04, raw["end"] - offset_s), 3)
        if idx == 0:
            raw["transition_in"] = "cut"
        new_els = []
        for el in raw["elements"]:
            el["start"] = round(max(0.0, el["start"] - offset_s), 3)
            if el.get("end") is not None:
                el["end"] = round(max(el["start"] + 0.01, el["end"] - offset_s), 3)
            el["props"] = _shift_dict(el["props"], offset_s)
            if el["type"] in ("text_line", "card") and "words" in el["props"]:
                for wd in el["props"]["words"]:
                    wd["start"] = round(max(0.0, wd["start"] - offset_s), 3)
                    wd["end"] = round(max(wd["start"], wd["end"] - offset_s), 3)
            new_els.append(el)
        raw["elements"] = new_els
        shifted.append(raw)
    video = timeline.video.model_copy(update={"duration_frames": max(1, duration_frames)})
    return Timeline.model_validate({"video": video.model_dump(mode="python"), "scenes": shifted})
