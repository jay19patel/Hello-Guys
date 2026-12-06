"""The Studio's typefaces (OFL, bundled in remotion/public/fonts so videos, posters and PDFs match):
Plus Jakarta Sans for titles, Inter for text, Noto Sans Devanagari / Gujarati for Hindi and Gujarati."""

import re
from functools import lru_cache
from pathlib import Path

from django.conf import settings

_GUJARATI = re.compile(r"[઀-૿]")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
FILES = {
    ("latin", "display"): "PlusJakartaSans-ExtraBold.ttf",
    ("latin", "title"): "PlusJakartaSans-SemiBold.ttf",
    ("latin", "body"): "Inter-Regular.ttf",
    ("latin", "strong"): "Inter-SemiBold.ttf",
    ("deva", "display"): "NotoSansDevanagari-Bold.ttf",
    ("deva", "title"): "NotoSansDevanagari-Bold.ttf",
    ("deva", "body"): "NotoSansDevanagari-Regular.ttf",
    ("deva", "strong"): "NotoSansDevanagari-Bold.ttf",
    ("guj", "display"): "NotoSansGujarati-Bold.ttf",
    ("guj", "title"): "NotoSansGujarati-Bold.ttf",
    ("guj", "body"): "NotoSansGujarati-Regular.ttf",
    ("guj", "strong"): "NotoSansGujarati-Bold.ttf",
}


def font_dir() -> Path:
    return Path(settings.STUDIO_REMOTION_DIR) / "public" / "fonts"


def script_of(text: str) -> str:
    """latin | deva | guj: the Noto fonts also cover Latin, so a mixed line uses the Indic font."""
    if _GUJARATI.search(text or ""):
        return "guj"
    return "deva" if _DEVANAGARI.search(text or "") else "latin"


def font_path(role: str, text: str = "") -> Path | None:
    """role: display (big titles) | title | body | strong. None when the bundled fonts are missing."""
    path = font_dir() / FILES[(script_of(text), role)]
    return path if path.exists() else None


@lru_cache(maxsize=128)
def pil_font(role: str, size: int, script: str = "latin"):
    from PIL import ImageFont

    path = font_dir() / FILES[(script, role)]
    return ImageFont.truetype(str(path), size) if path.exists() else ImageFont.load_default(size=size)
