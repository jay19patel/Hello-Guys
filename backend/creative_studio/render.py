"""Renderers: Pillow for images, fpdf2 for PDFs, Remotion (Node) + Edge TTS voiceover for short videos.
Each returns (bytes, file extension); tasks.py saves the file and the status."""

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
from PIL import Image

from creative_studio.models import CreativeAsset

logger = logging.getLogger(__name__)

# shortcut: one brand palette in code, move to SiteSettings when the brand needs to change from the UI.
PRIMARY, SECONDARY = "#4f46e5", "#0ea5e9"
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
    return Path(track.file.path) if track else builtin_sound("music")


def _slot_files(asset: CreativeAsset) -> dict[str, Path]:
    """Attached pictures by slot ("logo", "photo", "scene-2", "section-1")."""
    if not asset.pk:  # unsaved (previews, tests): nothing attached yet
        return {}
    return {img.slot: Path(img.file.path) for img in asset.images.all() if img.file}


def _rgb(hex_color: str) -> tuple[int, int, int]:
    return tuple(int(hex_color[i:i + 2], 16) for i in (1, 3, 5))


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


def _gradient(size: tuple[int, int]):
    from PIL import Image

    w, h = size
    a, b = _rgb(PRIMARY), _rgb(SECONDARY)
    column = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / max(h - 1, 1)
        column.putpixel((0, y), tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)))
    return column.resize((w, h))


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + [line] if line else lines


def _marked_words(text: str) -> list[tuple[str, bool]]:
    """ "AI replies in *seconds*" → [("AI", False), ("replies", False), ("in", False), ("seconds", True)]"""
    words, on = [], False
    for part in re.split(r"(\*)", text or ""):
        if part == "*":
            on = not on
            continue
        for w in part.split():
            if words and not re.search(r"\w", w) and not part[:part.index(w)].endswith((" ", "\n")):
                words[-1] = (words[-1][0] + w, words[-1][1])  # "*midnight*?" keeps the "?" on the word
            else:
                words.append((w, on))
    return words


def _marked_height(text: str, role: str, size: int, max_width: int, line_gap: float = 1.12) -> int:
    """How tall _draw_marked would be, so layouts can be built from the bottom up."""
    from PIL import ImageDraw

    from creative_studio.fonts import pil_font, script_of

    font = pil_font(role, size, script_of(text))
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    space, rows, width = draw.textlength(" ", font=font), 1, 0.0
    for word, _ in _marked_words(text):
        w = draw.textlength(word, font=font)
        if width and width + space + w > max_width:
            rows, width = rows + 1, w
        else:
            width += (space if width else 0) + w
    return int(rows * size * line_gap)


def _draw_marked(img, xy, text: str, role: str, size: int, max_width: int, color, accent, line_gap: float = 1.12) -> int:
    """Draw a title whose *marked* words get the accent colour on a soft marker. Returns the y below the text."""
    from PIL import ImageDraw

    from creative_studio.fonts import pil_font, script_of

    font = pil_font(role, size, script_of(text))
    draw = ImageDraw.Draw(img)
    space = draw.textlength(" ", font=font)
    lines, line, width = [], [], 0.0
    for word, mark in _marked_words(text):
        w = draw.textlength(word, font=font)
        if line and width + space + w > max_width:
            lines.append(line)
            line, width = [], 0.0
        line.append((word, mark, w))
        width += (space if len(line) > 1 else 0) + w
    if line:
        lines.append(line)
    x0, y = xy
    step = int(size * line_gap)
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    marker = ImageDraw.Draw(overlay)
    for row in lines:
        x = x0
        for word, mark, w in row:
            if mark:
                marker.rounded_rectangle((x - size * 0.08, y + size * 0.55, x + w + size * 0.08, y + size * 1.02),
                                         radius=int(size * 0.12), fill=(*accent, 70))
            x += w + space
        y += step
    img.alpha_composite(overlay)
    y = xy[1]
    for row in lines:
        x = x0
        for word, mark, w in row:
            draw.text((x, y), word, font=font, fill=accent if mark else color)
            x += w + space
        y += step
    return y


def _poster_background(size: tuple[int, int], seed: int):
    """Deep navy with two soft brand-colour glows and a faint grid (matches the product videos)."""
    from PIL import ImageDraw, ImageFilter

    w, h = size
    img = Image.new("RGBA", size, (11, 16, 32, 255))
    glow = Image.new("RGBA", size, (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    spots = [(0.2, 0.15), (0.85, 0.3), (0.3, 0.85), (0.8, 0.9)]
    for i, color in enumerate((PRIMARY, SECONDARY)):
        cx, cy = spots[(seed + i * 2) % len(spots)]
        r = int(w * (0.55 if i == 0 else 0.45))
        g.ellipse((cx * w - r, cy * h - r, cx * w + r, cy * h + r), fill=(*_rgb(color), 120 if i == 0 else 90))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(w * 0.12)))
    lines = Image.new("RGBA", size, (0, 0, 0, 0))  # drawn on its own layer: ImageDraw does not blend alpha
    grid = ImageDraw.Draw(lines)
    for x in range(0, w, int(w * 0.06)):
        grid.line((x, 0, x, h), fill=(255, 255, 255, 9))
    for y in range(0, h, int(w * 0.06)):
        grid.line((0, y, w, y), fill=(255, 255, 255, 9))
    img.alpha_composite(lines)
    return img


def render_image(asset: CreativeAsset) -> tuple[bytes, str]:
    """A poster, or a carousel of posters (a ZIP of PNGs; the page also offers it as one PDF for LinkedIn)."""
    from creative_studio.script import normalized

    asset.script = normalized(asset)  # older single images become a one-slide poster
    slides = asset.script.get("slides") or []
    if not slides:
        raise RenderError("The poster has no slides.")
    pages = [_render_slide(asset, i, slide, len(slides)) for i, slide in enumerate(slides)]
    if len(pages) == 1:
        return pages[0], "png"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, page in enumerate(pages, 1):
            zf.writestr(f"slide-{i:02d}.png", page)
    return out.getvalue(), "zip"


def _render_slide(asset: CreativeAsset, index: int, slide: dict, total: int) -> bytes:
    from PIL import ImageDraw

    from creative_studio.fonts import pil_font, script_of

    s, (w, h) = asset.script, asset.size
    files = _slot_files(asset)
    u = w / 100
    white, muted, accent = (248, 250, 252), (203, 213, 225), _rgb(SECONDARY)
    img = _poster_background((w, h), index)
    kind = slide.get("type", "point")
    pad = int(u * 8)
    if kind == "cover":
        bg = _cover(Image.open(files["photo"]).convert("RGB"), (w, h)) if "photo" in files else \
            (_ai_background(s.get("image_prompt", ""), (w, h)) if index == 0 else None)
        if bg is not None:
            img = bg.convert("RGBA")
            shade = Image.new("L", (1, h))
            for y in range(h):  # a light tint everywhere, then a deep fade under the text block
                shade.putpixel((0, y), int(70 + 175 * max(0.0, min(1.0, (y / h - 0.25) / 0.45))))
            img = Image.alpha_composite(img, Image.merge("RGBA", (*[Image.new("L", (w, h), 11)] * 3, shade.resize((w, h)))))
    draw = ImageDraw.Draw(img)

    # Header: logo (or brand name) and the slide counter.
    if "logo" in files:
        logo = Image.open(files["logo"]).convert("RGBA")
        logo.thumbnail((int(u * 30), int(u * 8)))
        img.alpha_composite(logo, (pad, pad))
    else:
        draw.text((pad, pad), _brand()["name"].upper(), font=pil_font("title", int(u * 3)), fill=white)
    if total > 1:
        counter = f"{index + 1}/{total}"
        cf = pil_font("strong", int(u * 2.8))
        draw.text((w - pad - draw.textlength(counter, font=cf), pad + u * 0.3), counter, font=cf, fill=muted)

    title, body = slide.get("title", ""), slide.get("body", "")
    body_font = pil_font("body", int(u * 4), script_of(body))
    if kind == "cover":
        lines = _wrap(draw, body, body_font, w - 2 * pad) if body else []
        footer = u * 14 if (total > 1 or s.get("cta")) else u * 4  # room for the Swipe pill / button and the dots
        title_size = int(u * 10)
        y = h - pad - footer - len(lines) * u * 5.4 - u * 3 - _marked_height(title, "display", title_size, w - 2 * pad)
        y = _draw_marked(img, (pad, y), title, "display", title_size, w - 2 * pad, white, accent)
        draw = ImageDraw.Draw(img)
        y += u * 3
        for line in lines:
            draw.text((pad, y), line, font=body_font, fill=muted)
            y += u * 5.4
        if total == 1 and s.get("cta"):
            _button(draw, (pad, h - pad - u * 10), s["cta"], u)
        elif total > 1:
            sw = pil_font("strong", int(u * 3))
            label = "Swipe →"
            tw = draw.textlength(label, font=sw)
            draw.rounded_rectangle((w - pad - tw - u * 6, h - pad - u * 7, w - pad, h - pad), radius=int(u * 3.5), fill=(*_rgb(PRIMARY), 255))
            draw.text((w - pad - tw - u * 3, h - pad - u * 5.5), label, font=sw, fill=white)
    elif kind == "stat":
        vf = pil_font("display", int(u * 26), script_of(slide.get("value", "")))
        y = h * 0.28
        draw.text((pad, y), slide.get("value") or "—", font=vf, fill=accent)
        y = _draw_marked(img, (pad, y + u * 30), title, "display", int(u * 7), w - 2 * pad, white, accent)
        draw = ImageDraw.Draw(img)
        for line in _wrap(draw, body, body_font, w - 2 * pad):
            draw.text((pad, y + u * 2), line, font=body_font, fill=muted)
            y += u * 5.4
    elif kind == "quote":
        draw.text((pad - u, h * 0.2), "“", font=pil_font("display", int(u * 30)), fill=accent)
        qf = pil_font("title", int(u * 5.6), script_of(body))
        y = h * 0.42
        for line in _wrap(draw, body or title, qf, w - 2 * pad):
            draw.text((pad, y), line, font=qf, fill=white)
            y += u * 7.2
        if body and title:
            draw.text((pad, y + u * 3), f"— {title}", font=pil_font("strong", int(u * 3.4), script_of(title)), fill=muted)
    elif kind == "cta":
        y = h * 0.34
        y = _draw_marked(img, (pad, y), title, "display", int(u * 9), w - 2 * pad, white, accent)
        draw = ImageDraw.Draw(img)
        for line in _wrap(draw, body, body_font, w - 2 * pad):
            draw.text((pad, y + u * 2), line, font=body_font, fill=muted)
            y += u * 5.4
        _button(draw, (pad, y + u * 6), s.get("cta") or "Get in touch", u)
        brand = _brand()
        contact = " · ".join(x for x in (brand["email"], brand["phone"]) if x)
        draw.text((pad, y + u * 20), contact, font=pil_font("body", int(u * 3.2)), fill=muted)
    else:  # point
        number = f"{index:02d}"
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(layer).text((pad - u, h * 0.14), number, font=pil_font("display", int(u * 30)), fill=(*accent, 70))
        img.alpha_composite(layer)
        y = h * 0.14 + u * 36
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle((pad, y, pad + u * 12, y + u * 1.2), radius=int(u), fill=accent)
        y = _draw_marked(img, (pad, y + u * 4), title, "display", int(u * 8), w - 2 * pad, white, accent)
        draw = ImageDraw.Draw(img)
        y += u * 2
        for line in _wrap(draw, body, body_font, w - 2 * pad):
            draw.text((pad, y), line, font=body_font, fill=muted)
            y += u * 5.6

    if total > 1:  # progress dots
        for i in range(total):
            x = pad + i * u * 3.4
            r = u * (1.1 if i == index else 0.8)
            cy = h - pad - u * 3.5
            draw.ellipse((x - r, cy - r, x + r, cy + r), fill=accent if i == index else (100, 116, 139))
    out = io.BytesIO()
    img.convert("RGB").save(out, "PNG", optimize=True)
    return out.getvalue()


def _button(draw, xy, label: str, u: float) -> None:
    from creative_studio.fonts import pil_font, script_of

    font = pil_font("strong", int(u * 3.8), script_of(label))
    x, y = xy
    tw = draw.textlength(label, font=font)
    draw.rounded_rectangle((x, y, x + tw + u * 9, y + u * 9), radius=int(u * 4.5), fill=(255, 255, 255))
    draw.text((x + u * 4.5, y + u * 2.2), label, font=font, fill=_rgb(PRIMARY))


def slides_from_output(asset: CreativeAsset) -> list[bytes]:
    """The rendered slides as PNG bytes (one PNG, or every PNG in the ZIP)."""
    if not asset.output:
        return []
    with asset.output.open("rb") as fh:
        data = fh.read()
    if not asset.output.name.endswith(".zip"):
        return [data]
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return [zf.read(n) for n in sorted(zf.namelist()) if n.endswith(".png")]


def slides_pdf(asset: CreativeAsset) -> bytes:
    """All slides as one PDF: LinkedIn shows a PDF upload as a swipeable carousel."""
    pages = [Image.open(io.BytesIO(b)).convert("RGB") for b in slides_from_output(asset)]
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=150)
    return out.getvalue()


# ---- pdf -------------------------------------------------------------------------------------

DOC_LABELS = {"proposal": "Project proposal", "brd": "Business Requirements Document", "frs": "Functional Requirements Specification",
              "requirements": "Project Requirements", "research": "Research paper"}
INK, MUTED_INK, LINE = (30, 32, 44), (100, 106, 120), (226, 230, 240)


def _new_pdf(asset: CreativeAsset, formal: bool):
    """An A4 FPDF with the Studio fonts (Hindi/Gujarati fall back to Noto, shaped by HarfBuzz) and header/footer."""
    from fpdf import FPDF

    from creative_studio.fonts import font_dir

    s, brand = asset.script, _brand()
    fonts = font_dir()
    title = s.get("title") or asset.title
    label = DOC_LABELS.get(asset.doc_type, "")

    class Doc(FPDF):
        def header(self):
            if formal and self.page_no() > 1:
                self.set_font("Body", "", 8)
                self.set_text_color(*MUTED_INK)
                self.set_y(10)
                self.cell(120, 5, title[:90], align="L")
                self.cell(0, 5, label, align="R", new_x="LMARGIN", new_y="NEXT")
                self.set_draw_color(*LINE)
                self.line(18, 16.5, 192, 16.5)
                self.set_y(24)

        def footer(self):
            self.set_y(-14)
            self.set_draw_color(*LINE)
            self.line(18, self.get_y() - 2, 192, self.get_y() - 2)
            self.set_font("Body", "", 8)
            self.set_text_color(*MUTED_INK)
            contact = " · ".join(x for x in (brand["name"], brand["email"], brand["phone"]) if x)
            self.cell(130, 6, contact + (" · Confidential" if formal else ""), align="L")
            self.cell(0, 6, f"Page {self.page_no()} of {{nb}}" if formal else f"{self.page_no()}", align="R")

    pdf = Doc(format="A4")
    pdf.set_margins(18, 18, 18)
    pdf.add_font("Display", "", str(fonts / "PlusJakartaSans-ExtraBold.ttf"))
    pdf.add_font("Heading", "", str(fonts / "PlusJakartaSans-SemiBold.ttf"))
    pdf.add_font("Body", "", str(fonts / "Inter-Regular.ttf"))
    pdf.add_font("Body", "B", str(fonts / "Inter-SemiBold.ttf"))
    for family, stem in (("Deva", "NotoSansDevanagari"), ("Guj", "NotoSansGujarati")):
        pdf.add_font(family, "", str(fonts / f"{stem}-Regular.ttf"))
        pdf.add_font(family, "B", str(fonts / f"{stem}-Bold.ttf"))
    pdf.set_fallback_fonts(["Deva", "Guj"], exact_match=False)
    pdf.set_text_shaping(True)  # joins Hindi/Gujarati letters and matras correctly (uharfbuzz)
    pdf.set_auto_page_break(auto=True, margin=22)
    return pdf


def _body_lines(pdf, body: str, primary, indent: float = 18) -> None:
    pdf.set_font("Body", "", 10.5)
    for line in (body or "").splitlines():
        line = line.strip()
        if not line:
            pdf.ln(2)
            continue
        if line[:2] in ("- ", "* ", "• "):
            pdf.set_x(indent + 4)
            pdf.set_text_color(*primary)
            pdf.cell(5, 5.8, "•")
            pdf.set_text_color(*INK)
            pdf.multi_cell(192 - indent - 9, 5.8, line[2:], align="L", new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_x(indent)
            pdf.set_text_color(*INK)
            pdf.multi_cell(192 - indent, 5.8, line, align="L", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1.2)


def _picture(pdf, picture: Path, max_h: float = 95) -> None:
    with Image.open(picture) as im:
        ratio = im.width / max(im.height, 1)
    ph = min(174 / ratio, max_h)
    pw = ph * ratio
    if pdf.get_y() + ph > 272:
        pdf.add_page()
    pdf.image(str(picture), x=18 + (174 - pw) / 2, y=pdf.get_y(), w=pw, h=ph)
    pdf.set_y(pdf.get_y() + ph + 4)


def _table(pdf, table: dict, primary) -> None:
    from fpdf.fonts import FontFace

    columns, rows = table["columns"], table["rows"]
    # Size columns by content, but never narrower than their header word, so "Priority" / "Must" never break mid-word.
    widths = [max(len(columns[i]) + 3, 9, min(40, max(len(str(r[i])) for r in rows))) for i in range(len(columns))]
    pdf.set_font("Body", "", 9)
    pdf.set_draw_color(*LINE)
    pdf.set_fill_color(244, 246, 251)  # zebra rows use the current fill and text colours
    pdf.set_text_color(*INK)
    with pdf.table(col_widths=tuple(widths), text_align="LEFT", line_height=4.8, padding=(1.8, 2.2),
                   headings_style=FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=primary),
                   cell_fill_color=(244, 246, 251), cell_fill_mode="ROWS", first_row_as_headings=True) as t:
        for row in [columns, *rows]:
            r = t.row()
            for cell in row:
                r.cell(str(cell))
    pdf.ln(4)


def render_pdf(asset: CreativeAsset) -> tuple[bytes, str]:
    from creative_studio.script import normalized

    asset.script = normalized(asset)  # applies today's clean-up (e.g. heading numbers) to older scripts
    formal = asset.doc_type != CreativeAsset.DocType.ONE_PAGER
    return (_render_document if formal else _render_one_pager)(asset), "pdf"


def _render_one_pager(asset: CreativeAsset) -> bytes:
    s, files = asset.script, _slot_files(asset)
    primary = _rgb(PRIMARY)
    pdf = _new_pdf(asset, formal=False)
    pdf.add_page()
    band = 74 if s.get("subtitle") else 60
    pdf.set_fill_color(*primary)
    pdf.rect(0, 0, 210, band, style="F")
    pdf.set_fill_color(*_rgb(SECONDARY))
    pdf.rect(0, band, 210, 2.2, style="F")
    text_w = 174
    if "logo" in files:
        with Image.open(files["logo"]) as logo:
            ratio = logo.width / max(logo.height, 1)
        lw = min(48, 14 * ratio)
        pdf.image(str(files["logo"]), x=192 - lw, y=14, w=lw, h=lw / ratio)
        text_w = 174 - lw - 6
    pdf.set_xy(18, 20)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Display", "", 26)
    pdf.multi_cell(text_w, 11, s.get("title") or asset.title, align="L", new_x="LMARGIN", new_y="NEXT")
    if s.get("subtitle"):
        pdf.ln(2)
        pdf.set_font("Body", "", 12.5)
        pdf.multi_cell(text_w, 6.5, s["subtitle"], align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(band + 12)
    for i, section in enumerate(s.get("sections", [])):
        if pdf.get_y() > 250:  # never strand a heading at the bottom of a page
            pdf.add_page()
        top = pdf.get_y()
        pdf.set_fill_color(*primary)
        pdf.rect(18, top + 1, 1.6, 7, style="F")
        pdf.set_xy(23, top)
        pdf.set_text_color(*primary)
        pdf.set_font("Heading", "", 14.5)
        pdf.multi_cell(169, 8, section["heading"], align="L", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)
        if picture := files.get(f"section-{i}"):
            _picture(pdf, picture)
        _body_lines(pdf, section["body"], primary)
        if section.get("table"):
            _table(pdf, section["table"], primary)
        pdf.ln(5)
    if s.get("cta"):
        if pdf.get_y() > 255:
            pdf.add_page()
        y = pdf.get_y() + 2
        pdf.set_fill_color(*primary)
        pdf.rect(18, y, 174, 22, style="F")
        pdf.set_xy(24, y + 5.5)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Body", "B", 12.5)
        pdf.multi_cell(162, 6.5, s["cta"], align="C")
    return bytes(pdf.output())


def _render_document(asset: CreativeAsset) -> bytes:
    """BRD / FRS / requirements / proposal / research: title page, contents, numbered sections, tables, references."""
    from django.utils import timezone

    s, files, brand = asset.script, _slot_files(asset), _brand()
    primary, secondary = _rgb(PRIMARY), _rgb(SECONDARY)
    meta = s.get("meta") or {}
    pdf = _new_pdf(asset, formal=True)

    # Title page
    pdf.add_page()
    pdf.set_fill_color(*primary)
    pdf.rect(0, 0, 210, 9, style="F")
    pdf.set_fill_color(*secondary)
    pdf.rect(0, 9, 210, 1.4, style="F")
    if "logo" in files:
        with Image.open(files["logo"]) as logo:
            ratio = logo.width / max(logo.height, 1)
        pdf.image(str(files["logo"]), x=18, y=26, h=14, w=min(60, 14 * ratio))
    else:
        pdf.set_xy(18, 28)
        pdf.set_font("Heading", "", 13)
        pdf.set_text_color(*primary)
        pdf.cell(0, 8, brand["name"])
    pdf.set_xy(18, 88)
    pdf.set_font("Body", "B", 10)
    pdf.set_text_color(*secondary)
    pdf.cell(0, 6, DOC_LABELS.get(asset.doc_type, "Document").upper(), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Display", "", 30)
    pdf.set_text_color(*INK)
    pdf.multi_cell(174, 13, s.get("title") or asset.title, align="L", new_x="LMARGIN", new_y="NEXT")
    if s.get("subtitle"):
        pdf.ln(3)
        pdf.set_font("Body", "", 13)
        pdf.set_text_color(*MUTED_INK)
        pdf.multi_cell(174, 7, s["subtitle"], align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(max(pdf.get_y() + 14, 190))
    info = [("Document", DOC_LABELS.get(asset.doc_type, "Document")), ("Version", meta.get("version") or "1.0"),
            ("Status", meta.get("status") or "Draft"), ("Date", timezone.localdate().strftime("%d %B %Y")),
            ("Prepared for", meta.get("prepared_for") or "—"), ("Prepared by", meta.get("prepared_by") or brand["name"])]
    pdf.set_draw_color(*LINE)
    for name, value in info:
        pdf.set_font("Body", "B", 9.5)
        pdf.set_text_color(*MUTED_INK)
        pdf.cell(40, 8, name, border="B")
        pdf.set_font("Body", "", 10)
        pdf.set_text_color(*INK)
        pdf.cell(134, 8, value, border="B", new_x="LMARGIN", new_y="NEXT")

    # Contents (filled in at the end with real page numbers)
    def contents(pdf, outline):
        pdf.set_xy(18, 26)
        pdf.set_font("Display", "", 20)
        pdf.set_text_color(*INK)
        pdf.cell(0, 12, "Contents", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)
        for entry in outline:
            indent = 18 + entry.level * 8
            pdf.set_x(indent)
            pdf.set_font("Body", "B" if entry.level == 0 else "", 10.5 if entry.level == 0 else 10)
            pdf.set_text_color(*(INK if entry.level == 0 else MUTED_INK))
            pdf.cell(174 - (indent - 18) - 14, 7.2, entry.name, link=pdf.add_link(page=entry.page_number))
            pdf.cell(14, 7.2, str(entry.page_number), align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.add_page()
    pdf.insert_toc_placeholder(contents, pages=1)  # also starts the next page for the first section
    if s.get("abstract"):
        pdf.start_section("Abstract", level=0)
        pdf.set_fill_color(244, 246, 251)
        pdf.set_font("Heading", "", 13)
        pdf.set_text_color(*primary)
        pdf.cell(0, 8, "Abstract", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Body", "", 10.5)
        pdf.set_text_color(*INK)
        pdf.multi_cell(174, 5.8, s["abstract"], align="L", fill=True, padding=4, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(6)

    n1 = n2 = 0
    for i, section in enumerate(s.get("sections", [])):
        if pdf.get_y() > 245:
            pdf.add_page()
        if section.get("level") == 2 and n1:
            n2 += 1
            number = f"{n1}.{n2}"
            pdf.start_section(f"{number}  {section['heading']}", level=1)
            pdf.ln(1)
            pdf.set_font("Heading", "", 12)
            pdf.set_text_color(*INK)
            pdf.multi_cell(174, 6.8, f"{number}  {section['heading']}", align="L", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1.5)
        else:
            n1, n2 = n1 + 1, 0
            number = str(n1)
            pdf.start_section(f"{number}  {section['heading']}", level=0)
            pdf.ln(2)
            pdf.set_font("Heading", "", 15)
            pdf.set_text_color(*primary)
            pdf.multi_cell(174, 8, f"{number}  {section['heading']}", align="L", new_x="LMARGIN", new_y="NEXT")
            y = pdf.get_y() + 0.8
            pdf.set_draw_color(*primary)
            pdf.set_line_width(0.5)
            pdf.line(18, y, 36, y)
            pdf.set_line_width(0.2)
            pdf.ln(4)
        if picture := files.get(f"section-{i}"):
            _picture(pdf, picture, max_h=85)
        _body_lines(pdf, section["body"], primary)
        if section.get("table"):
            pdf.ln(1)
            _table(pdf, section["table"], primary)
        pdf.ln(3)

    if s.get("references"):
        if pdf.get_y() > 235:
            pdf.add_page()
        n1 += 1
        pdf.start_section(f"{n1}  References", level=0)
        pdf.set_font("Heading", "", 15)
        pdf.set_text_color(*primary)
        pdf.cell(0, 8, f"{n1}  References", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
        pdf.set_font("Body", "", 9.5)
        pdf.set_text_color(*INK)
        for k, ref in enumerate(s["references"], 1):
            pdf.set_x(18)
            pdf.cell(9, 5.4, f"[{k}]")
            pdf.multi_cell(165, 5.4, ref, align="L", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
    if s.get("cta"):
        pdf.ln(4)
        pdf.set_fill_color(244, 246, 251)
        pdf.set_font("Body", "B", 11)
        pdf.set_text_color(*primary)
        pdf.multi_cell(174, 6.5, s["cta"], align="C", fill=True, padding=4)
    return bytes(pdf.output())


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


def render_video(asset: CreativeAsset) -> tuple[bytes, str]:
    """Short video (composition "Short") or SaaS product video (composition "Product"), both with voiceover."""
    from hello_guy_ai.services.voice import synthesize_speech

    root = Path(settings.STUDIO_REMOTION_DIR)
    cli = root / "node_modules" / ".bin" / "remotion"
    if not cli.exists():
        raise RenderError(f"Remotion is not installed. Run `npm ci` in {root}.")
    w, h = asset.size
    product = asset.kind == CreativeAsset.Kind.PRODUCT
    files = _slot_files(asset)
    with tempfile.TemporaryDirectory(prefix="studio-") as tmp:
        job = Path(tmp)
        scenes = []
        for i, scene in enumerate(asset.script.get("scenes", [])):
            audio, seconds = "", 2.5
            if scene.get("voiceover"):
                (job / f"scene-{i}.mp3").write_bytes(synthesize_speech(scene["voiceover"], voice=asset.voice))
                audio, seconds = f"scene-{i}.mp3", _seconds(job / f"scene-{i}.mp3") + 0.5  # a breath between scenes
            frames = max(75 if product else 45, math.ceil(seconds * FPS))  # product scenes animate more: give them time
            scenes.append({"text": scene.get("text") or scene.get("voiceover", ""), "audio": audio, "frames": frames,
                           **({"type": scene.get("type", "feature"), "sub": scene.get("sub", []), "value": scene.get("value", "")}
                              if product else {"caption": scene.get("voiceover", "")})})
            if product and (shot := files.get(f"scene-{i}")):
                scenes[-1]["shot"] = _stage_file(shot, job, f"shot-{i}")
        if not scenes:
            raise RenderError("The script has no scenes.")
        brand = _brand()
        props = {"width": w, "height": h, "fps": FPS, "scenes": scenes,
                 "brand": {"name": brand["name"], "primary": PRIMARY, "secondary": SECONDARY,
                           "contact": " · ".join(x for x in (brand["email"], brand["phone"]) if x)}}
        if product:
            props["product"] = asset.script.get("product") or asset.title
            if "logo" in files:
                props["logo"] = _stage_file(files["logo"], job, "logo")
        from creative_studio.sounds import builtin_sound

        if (music := music_path(asset)) is not None:
            # Uploaded tracks come at any loudness: level them so the voiceover always sits clearly on top.
            done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(music), "-af", "loudnorm=I=-23:TP=-2:LRA=11",
                                   "-ar", "44100", "-b:a", "160k", str(job / "music.mp3")], capture_output=True, timeout=180)
            props["music"] = "music.mp3" if done.returncode == 0 else _stage_file(music, job, "music")
        for sfx in ("whoosh", "click"):
            shutil.copyfile(builtin_sound(sfx), job / f"{sfx}.mp3")
        from creative_studio.fonts import font_dir

        if font_dir().exists():  # the job folder is Remotion's public dir: it needs the fonts too
            shutil.copytree(font_dir(), job / "fonts")
        props["sfx"] = True
        (job / "props.json").write_text(json.dumps(props))
        out = job / "out.mp4"
        try:
            result = subprocess.run(
                [str(cli), "render", "src/index.ts", "Product" if product else "Short", str(out), f"--props={job / 'props.json'}",
                 f"--public-dir={job}", "--log=error", "--timeout=120000"],
                cwd=root, capture_output=True, text=True, timeout=20 * 60,
                # Node 18 (Debian) resolves localhost to ::1 first while Remotion's asset server listens on IPv4.
                env={**os.environ, "NODE_OPTIONS": "--dns-result-order=ipv4first"},
            )
        except subprocess.TimeoutExpired:
            raise RenderError("Rendering took longer than 20 minutes and was stopped.") from None
        if result.returncode != 0 or not out.exists():
            raise RenderError("Remotion failed: " + (result.stderr or result.stdout).strip()[-800:])
        return out.read_bytes(), "mp4"


RENDERERS = {CreativeAsset.Kind.IMAGE: render_image, CreativeAsset.Kind.PDF: render_pdf, CreativeAsset.Kind.VIDEO: render_video,
             CreativeAsset.Kind.PRODUCT: render_video}
