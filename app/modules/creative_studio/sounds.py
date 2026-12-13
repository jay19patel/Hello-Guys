"""Built-in sounds for videos: transition whoosh, UI click, and fallback music bed."""

from __future__ import annotations

import subprocess
from pathlib import Path

from app.core.config import get_settings

# One bar per chord, 4 s each: Am - F - C - G (root, third, fifth in Hz).
_CHORDS = (
    (220.0, 261.63, 329.63),
    (174.61, 220.0, 261.63),
    (261.63, 329.63, 392.0),
    (196.0, 246.94, 293.66),
)


def _pad() -> str:
    def chord(notes: tuple[float, ...]) -> str:
        return "+".join(f"sin(2*PI*{n}*t)" for n in notes)

    pad = chord(_CHORDS[3])
    for i in (2, 1, 0):
        pad = f"if(lt(mod(t\\,16)\\,{4 * (i + 1)})\\,{chord(_CHORDS[i])}\\,{pad})"
    kick = "0.55*sin(2*PI*52*t)*exp(-mod(t\\,0.6)*14)"
    hat = "0.04*(random(0)-0.5)*exp(-mod(t+0.3\\,0.6)*40)"
    return f"aevalsrc='0.06*({pad})*(0.75+0.25*sin(2*PI*t/4))+{kick}+{hat}':s=44100:d=64"


RECIPES: dict[str, list[str]] = {
    "whoosh": [
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=d=0.55:color=pink:amplitude=0.9",
        "-af",
        "highpass=f=400,lowpass=f=3500,afade=t=in:d=0.22,afade=t=out:st=0.22:d=0.33,volume=0.9",
    ],
    "click": [
        "-f",
        "lavfi",
        "-i",
        "sine=f=2200:d=0.035",
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=d=0.02:color=white:amplitude=0.4",
        "-filter_complex",
        "[0][1]amix=inputs=2,afade=t=out:st=0.01:d=0.025,volume=1.6",
    ],
    "music": [
        "-f",
        "lavfi",
        "-i",
        _pad(),
        "-af",
        "lowpass=f=2400,acompressor,afade=t=in:d=1.5,volume=1.2",
    ],
}

BUNDLED: dict[str, Path] = {
    "music": Path(__file__).resolve().parent / "music" / "speed-returns.mp3",
}


def builtin_sound(name: str, *, media_root: Path | None = None) -> Path:
    """Return path to a built-in sound: bundled file or cached ffmpeg-generated MP3."""
    if (bundled := BUNDLED.get(name)) and bundled.exists():
        return bundled
    root = media_root or get_settings().media_root
    path = root / "creative_studio" / "sounds" / f"{name}.mp3"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp.mp3")
        subprocess.run(  # noqa: S603
            ["ffmpeg", "-v", "error", "-y", *RECIPES[name], "-ac", "2", "-b:a", "160k", str(tmp)],  # noqa: S607
            check=True,
            capture_output=True,
            timeout=120,
        )
        tmp.rename(path)
    return path
