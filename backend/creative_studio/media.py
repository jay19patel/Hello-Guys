"""Pictures and music users attach: which picture slots an asset has, and safe upload checks."""

import subprocess
import tempfile
from pathlib import Path

from creative_studio.models import AssetImage, CreativeAsset

MAX_IMAGE_MB = 8
MAX_MUSIC_MB = 20
IMAGE_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
MUSIC_EXTENSIONS = {".mp3", ".m4a", ".wav", ".ogg", ".aac"}


def image_slots(asset: CreativeAsset) -> list[dict]:
    """The pictures this asset can use, with what each should show. "recommended" ones make a clear difference."""
    s = asset.script or {}
    slots = []
    if asset.kind == CreativeAsset.Kind.PACK:
        for i, beat in enumerate(s.get("beats", [])):
            if (beat.get("visual") or {}).get("type") in ("device", "screens"):
                slots.append({"slot": f"beat-{i}", "label": f"Screenshot: {(beat.get('title') or beat.get('say', ''))[:80]}".replace("*", ""),
                              "recommended": True, "hint": "Your real product screen, shown in the laptop / screen wall of this beat. "
                              "Desktop browser, 16:10, at least 1600 px wide, no personal data."})
        slots.append({"slot": "logo", "label": "Logo or profile picture", "recommended": False,
                      "hint": "Square PNG. Shown on the follow card and the logo reveal."})
    elif asset.kind == CreativeAsset.Kind.PRODUCT:
        for i, scene in enumerate(s.get("scenes", [])):
            if scene.get("type") == "feature" or scene.get("screen"):
                slots.append({"slot": f"scene-{i}", "label": f"Screenshot: {scene.get('screen') or scene.get('voiceover', '')[:80]}",
                              "recommended": True, "hint": "The product screen that shows this, shown in an app window while it is "
                              "said. Desktop browser, 16:9, at least 1600 px wide, no personal data."})
        slots.append({"slot": "logo", "label": "Product logo", "recommended": True,
                      "hint": "Square PNG (or with a transparent background). Shown on the end screen and the follow card."})
    elif asset.kind == CreativeAsset.Kind.VIDEO:
        slots.append({"slot": "logo", "label": "Logo or profile picture", "recommended": False,
                      "hint": "Square PNG. Shown on the end screen next to your handle."})
    elif asset.kind == CreativeAsset.Kind.IMAGE:
        slots += [{"slot": "photo", "label": "Photo or screenshot", "recommended": True,
                   "hint": "The main picture behind the text. Keep the lower half calm: the headline goes there."},
                  {"slot": "logo", "label": "Logo", "recommended": False, "hint": "PNG with a transparent background, placed top-left."}]
    return slots


def images_by_slot(asset: CreativeAsset) -> dict[str, AssetImage]:
    return {img.slot: img for img in asset.images.all()}


def check_image(upload) -> str:
    """Validate an uploaded picture and return its extension. Raises ValueError with a message for the user."""
    from PIL import Image, UnidentifiedImageError

    if upload.size > MAX_IMAGE_MB * 1024 * 1024:
        raise ValueError(f"Pictures must be under {MAX_IMAGE_MB} MB.")
    try:
        with Image.open(upload) as img:
            fmt = img.format
            img.verify()  # a broken or disguised file fails here, before it reaches the renderer
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise ValueError("That file is not a picture we can read. Use PNG, JPG or WebP.") from None
    finally:
        upload.seek(0)
    if fmt not in IMAGE_FORMATS:
        raise ValueError("Use PNG, JPG or WebP.")
    return IMAGE_FORMATS[fmt]


def check_music(upload) -> None:
    """Validate an uploaded music file by asking ffprobe for its length."""
    if Path(upload.name).suffix.lower() not in MUSIC_EXTENSIONS:
        raise ValueError("Use MP3, M4A, WAV, OGG or AAC.")
    if upload.size > MAX_MUSIC_MB * 1024 * 1024:
        raise ValueError(f"Music must be under {MAX_MUSIC_MB} MB.")
    with tempfile.NamedTemporaryFile(suffix=Path(upload.name).suffix) as tmp:
        for chunk in upload.chunks():
            tmp.write(chunk)
        tmp.flush()
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", tmp.name],
                             capture_output=True, text=True, timeout=30)
    upload.seek(0)
    try:
        seconds = float(out.stdout.strip())
    except ValueError:
        raise ValueError("That file is not audio we can read.") from None
    if seconds < 10:
        raise ValueError("Pick a track of at least 10 seconds (it loops under the video).")


def voice_sample(upload) -> bytes:
    """A recording for voice cloning, as the 24 kHz mono WAV Chatterbox reads (at most 30 s, silence trimmed).
    Raises ValueError with a message for the user."""
    if Path(upload.name).suffix.lower() not in MUSIC_EXTENSIONS | {".webm"}:
        raise ValueError("Use MP3, M4A, WAV, OGG, AAC or WEBM.")
    if upload.size > MAX_MUSIC_MB * 1024 * 1024:
        raise ValueError(f"Recordings must be under {MAX_MUSIC_MB} MB.")
    with tempfile.TemporaryDirectory() as d:
        src, out = Path(d) / f"in{Path(upload.name).suffix.lower()}", Path(d) / "voice.wav"
        with open(src, "wb") as f:
            for chunk in upload.chunks():
                f.write(chunk)
        done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-af",
                               "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                               "silenceremove=start_periods=1:start_threshold=-45dB,areverse",
                               "-t", "30", "-ac", "1", "-ar", "24000", "-sample_fmt", "s16", str(out)],
                              capture_output=True, timeout=120)
        if done.returncode != 0 or not out.exists():
            raise ValueError("That file is not audio we can read.")
        seconds = (out.stat().st_size - 44) / 2 / 24000
        if seconds < 8:
            raise ValueError("Record at least 10 seconds of clear speech (no music, one voice).")
        return out.read_bytes()
