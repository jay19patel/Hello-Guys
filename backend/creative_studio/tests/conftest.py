"""Fakes for the outside tools Creative Studio drives: Remotion (render and poster stills), ffmpeg and the voice.
Tests then check what Python planned (the timeline, the files staged, the mix) without Node, a GPU or the network."""

import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from creative_studio import render

PUBLIC = Path(__file__).resolve().parents[3] / "remotion" / "public"
STICKERS = sorted(p.stem for p in (PUBLIC / "stickers").glob("*.png"))


def _png(size: tuple[int, int]) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, "#123456").save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def remotion(settings, tmp_path):
    """A fake Remotion project; `seen` collects the props, the public-dir files and every ffmpeg command."""
    root = tmp_path / "remotion"
    (root / "node_modules" / ".bin").mkdir(parents=True)
    (root / "node_modules" / ".bin" / "remotion").write_text("")
    for folder, names, ext in (("stickers", STICKERS, "png"), ("sfx", ("pop",), "wav")):
        (root / "public" / folder).mkdir(parents=True)
        for name in names:
            (root / "public" / folder / f"{name}.{ext}").write_bytes(b"x")
    (root / "public" / "fonts").symlink_to(PUBLIC / "fonts")  # the real fonts: PDFs and posters measure text with them
    settings.STUDIO_REMOTION_DIR = str(root)
    seen: dict = {"ffmpeg": []}
    ok = type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()

    def fake_run(cmd, **kw):
        if cmd[0] == "ffmpeg":
            seen["ffmpeg"].append(cmd)
            Path(cmd[-1]).write_bytes(b"mp4" if cmd[-1].endswith(".mp4") else b"RIFF")
            return ok
        if cmd[0] == "node":  # stills.mjs <props> <public> <out> <frame>...
            props = json.loads(Path(cmd[2]).read_text())
            seen.update(props=props, frames=cmd[5:], files=sorted(p.name for p in Path(cmd[3]).iterdir()))
            video = props["timeline"]["video"]
            for i, _ in enumerate(cmd[5:], 1):
                (Path(cmd[4]) / f"slide-{i:02d}.png").write_bytes(_png((video["width"], video["height"])))
            return ok
        job = Path(next(c for c in cmd if c.startswith("--public-dir=")).split("=", 1)[1])  # remotion render
        seen.update(props=json.loads((job / "props.json").read_text()), files=sorted(p.name for p in job.iterdir()),
                    composition=cmd[3])
        Path(cmd[4]).write_bytes(b"silent")
        return ok

    with patch.object(render.subprocess, "run", side_effect=fake_run), patch.object(render, "_seconds", return_value=12.0):
        yield seen


@pytest.fixture
def voice():
    """A fake narrator: every sentence takes 0.3 s per word and every word is "heard" at its time."""
    from creative_studio import narrator

    calls = []

    def fake_narrate(voiceovers, voice_id, out):
        calls.append(voice_id)
        units, t = [], 0.0
        for text, pause in narrator.sentences(voiceovers):
            words = []
            for w in text.split():
                words.append([w.strip(".,?!"), round(t, 3), round(t + 0.25, 3)])
                t += 0.3
            units.append({"text": text, "start": words[0][1], "end": words[-1][2], "words": words})
            t += pause
        Path(out).write_bytes(b"RIFF")
        return units, "Chatterbox · Test voice"

    with patch.object(narrator, "narrate", side_effect=fake_narrate):
        yield calls


def spoken(timeline: dict) -> list[str]:
    """Every word the video shows, in order."""
    return [w["text"] for s in timeline["scenes"] for e in s["elements"] if e["type"] in ("text_line", "card")
            for w in e["props"]["words"]]


def elements(timeline: dict, kind: str) -> list[dict]:
    return [e for s in timeline["scenes"] for e in s["elements"] if e["type"] == kind]
