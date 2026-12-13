"""Media helpers & safe upload validation for Creative Studio images, music, and voices."""

from __future__ import annotations

import io
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from app.core.config import get_settings
from app.modules.creative_studio.models.studio_models import CreativeAsset

MAX_IMAGE_MB = 8
MAX_MUSIC_MB = 20
IMAGE_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
MUSIC_EXTENSIONS = {".mp3", ".m4a", ".wav", ".ogg", ".aac"}


def resolve_media_path(raw: str, *, media_root: Path | None = None) -> Path:
    """Resolve a stored relative or absolute media path safely under media_root."""
    root = (media_root or get_settings().media_root).resolve()
    p = Path(raw)
    if p.is_absolute():
        return p
    return (root / p).resolve()


def save_media_bytes(rel_path: str, data: bytes, *, media_root: Path | None = None) -> str:
    """Write bytes to media_root/rel_path atomically and return rel_path."""
    root = (media_root or get_settings().media_root).resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root):
        raise ValueError("Invalid media path.")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(target)
    return rel_path


def delete_media_file(raw: str, *, media_root: Path | None = None) -> None:
    """Remove a media file on disk if it exists."""
    if not raw:
        return
    try:
        p = resolve_media_path(raw, media_root=media_root)
        if p.exists() and p.is_file():
            p.unlink()
    except OSError:
        return


def image_slots(asset: CreativeAsset) -> list[dict[str, Any]]:
    """Return picture slots an asset can use, with recommended flags and user hints."""
    s = asset.script_json or {}
    slots: list[dict[str, Any]] = []
    if asset.kind == "pack":
        for i, beat in enumerate(s.get("beats") or []):
            if (beat.get("visual") or {}).get("type") in ("device", "screens"):
                label_txt = str(beat.get("title") or beat.get("say") or "")[:80].replace("*", "")
                slots.append(
                    {
                        "slot": f"beat-{i}",
                        "label": f"Screenshot: {label_txt}",
                        "recommended": True,
                        "hint": (
                            "Your real product screen, shown in the laptop / screen wall here. "
                            "Desktop browser, 16:10, at least 1600 px wide, no personal data."
                        ),
                    }
                )
        slots.append(
            {
                "slot": "logo",
                "label": "Logo or profile picture",
                "recommended": False,
                "hint": "Square PNG. Shown on the follow card and the logo reveal.",
            }
        )
    elif asset.kind == "product":
        for i, scene in enumerate(s.get("scenes") or []):
            if scene.get("type") == "feature" or scene.get("screen"):
                label_txt = str(scene.get("screen") or scene.get("voiceover") or "")[:80]
                slots.append(
                    {
                        "slot": f"scene-{i}",
                        "label": f"Screenshot: {label_txt}",
                        "recommended": True,
                        "hint": (
                            "Product screen shown in an app window while it is said. "
                            "Desktop browser, 16:9, at least 1600 px wide, no personal data."
                        ),
                    }
                )
        slots.append(
            {
                "slot": "logo",
                "label": "Product logo",
                "recommended": True,
                "hint": "Square PNG (or transparent). Shown on the end screen and follow card.",
            }
        )
    elif asset.kind == "video":
        slots.append(
            {
                "slot": "logo",
                "label": "Logo or profile picture",
                "recommended": False,
                "hint": "Square PNG. Shown on the end screen next to your handle.",
            }
        )
    elif asset.kind == "image":
        slots += [
            {
                "slot": "photo",
                "label": "Photo or screenshot",
                "recommended": True,
                "hint": (
                    "The main picture behind the text. Keep the lower half calm: "
                    "the headline goes there."
                ),
            },
            {
                "slot": "logo",
                "label": "Logo",
                "recommended": False,
                "hint": "PNG with a transparent background, placed top-left.",
            },
        ]
    return slots


def check_image_bytes(data: bytes) -> str:
    """Validate uploaded picture bytes and return canonical extension ('png'|'jpg'|'webp')."""
    if not data:
        raise ValueError("Uploaded picture is empty.")
    if len(data) > MAX_IMAGE_MB * 1024 * 1024:
        raise ValueError(f"Pictures must be under {MAX_IMAGE_MB} MB.")
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format
            img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError("That file is not a picture we can read. Use PNG, JPG or WebP.") from exc
    if fmt not in IMAGE_FORMATS:
        raise ValueError("Use PNG, JPG or WebP.")
    return IMAGE_FORMATS[fmt]


def check_music_bytes(data: bytes, filename: str) -> None:
    """Validate uploaded music bytes using ffprobe (must be >= 10 s)."""
    suffix = Path(filename or "").suffix.lower()
    if suffix not in MUSIC_EXTENSIONS:
        raise ValueError("Use MP3, M4A, WAV, OGG or AAC.")
    if len(data) > MAX_MUSIC_MB * 1024 * 1024:
        raise ValueError(f"Music must be under {MAX_MUSIC_MB} MB.")
    with tempfile.NamedTemporaryFile(suffix=suffix) as tmp:
        tmp.write(data)
        tmp.flush()
        out = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                tmp.name,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    try:
        seconds = float(out.stdout.strip())
    except ValueError as exc:
        raise ValueError("That file is not audio we can read.") from exc
    if seconds < 10:
        raise ValueError("Pick a track of at least 10 seconds (it loops under the video).")


def voice_sample_bytes(data: bytes, filename: str) -> bytes:
    """Convert uploaded voice recording to 24 kHz mono WAV (max 30 s, >= 8 s speech)."""
    suffix = Path(filename or "").suffix.lower()
    if suffix not in MUSIC_EXTENSIONS | {".webm"}:
        raise ValueError("Use MP3, M4A, WAV, OGG, AAC or WEBM.")
    if len(data) > MAX_MUSIC_MB * 1024 * 1024:
        raise ValueError(f"Recordings must be under {MAX_MUSIC_MB} MB.")
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / f"in{suffix}"
        out = Path(d) / "voice.wav"
        src.write_bytes(data)
        done = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(src),
                "-af",
                (
                    "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                    "silenceremove=start_periods=1:start_threshold=-45dB,areverse"
                ),
                "-t",
                "30",
                "-ac",
                "1",
                "-ar",
                "24000",
                "-sample_fmt",
                "s16",
                str(out),
            ],
            capture_output=True,
            timeout=120,
        )
        if done.returncode != 0 or not out.exists():
            raise ValueError("That file is not audio we can read.")
        seconds = (out.stat().st_size - 44) / 2 / 24000
        if seconds < 8:
            raise ValueError("Record at least 10 seconds of clear speech (no music, one voice).")
        return out.read_bytes()
