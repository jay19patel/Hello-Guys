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
    """Fake Remotion + HyperFrames projects; `seen` collects props, HyperFrames projects, public files and ffmpeg commands."""
    root = tmp_path / "remotion"
    (root / "node_modules" / ".bin").mkdir(parents=True)
    (root / "node_modules" / ".bin" / "remotion").write_text("")
    for folder, names, ext in (("stickers", STICKERS, "png"), ("sfx", ("pop",), "wav")):
        (root / "public" / folder).mkdir(parents=True)
        for name in names:
            (root / "public" / folder / f"{name}.{ext}").write_bytes(b"x")
    (root / "public" / "fonts").symlink_to(PUBLIC / "fonts")  # the real fonts: PDFs and posters measure text with them
    settings.STUDIO_REMOTION_DIR = str(root)

    hf_root = tmp_path / "hyperframes"
    (hf_root / "node_modules" / ".bin").mkdir(parents=True)
    (hf_root / "node_modules" / ".bin" / "hyperframes").write_text("")
    gsap_dir = hf_root / "node_modules" / "hyperframes" / "dist" / "vendor" / "npm" / "gsap@3.14.2" / "dist"
    gsap_dir.mkdir(parents=True)
    (gsap_dir / "gsap.min.js").write_text("// gsap")
    settings.STUDIO_HYPERFRAMES_DIR = str(hf_root)

    seen: dict = {"ffmpeg": [], "hyperframes_projects": [], "remotion_cmds": []}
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
        if Path(cmd[0]).name == "hyperframes" and cmd[1] == "snapshot":  # snapshot <dir> --at a,b --no-end -o <out>
            proj, out_dir = Path(cmd[2]), Path(cmd[cmd.index("-o") + 1])
            seen["hyperframes_projects"].append({"dir": proj, "index_html": (proj / "index.html").read_text(encoding="utf-8"),
                                                 "snapshot": cmd[cmd.index("--at") + 1].split(",")})
            out_dir.mkdir(parents=True, exist_ok=True)
            for k, t in enumerate(cmd[cmd.index("--at") + 1].split(",")):
                (out_dir / f"frame-{k:02d}-at-{t}s.png").write_bytes(_png((1080, 1350)))
            return ok
        if cmd[0].endswith("/hyperframes") or Path(cmd[0]).name == "hyperframes":
            proj = Path(cmd[2])
            out_path = Path(cmd[cmd.index("--output") + 1])
            seen["hyperframes_projects"].append({
                "dir": proj,
                "index_html": (proj / "index.html").read_text(encoding="utf-8"),
                "compositions": sorted(p.name for p in (proj / "compositions").glob("*.html")),
                "assets": sorted(str(p.relative_to(proj / "assets")) for p in (proj / "assets").rglob("*")) if (proj / "assets").exists() else [],
            })
            out_path.write_bytes(b"hf-silent")
            return ok
        job = Path(next(c for c in cmd if c.startswith("--public-dir=")).split("=", 1)[1])  # remotion render
        seen["remotion_cmds"].append(cmd)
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


def pack_json(index_html: str) -> dict:
    """The window.PACK data a pack project's index.html carries."""
    return json.loads(index_html.split("window.PACK = ", 1)[1].split(";</script>", 1)[0])


@pytest.fixture
def pack_render():
    """A fake content pack render (all three parts), for page and pipeline tests that do not need HyperFrames."""
    import zipfile

    from creative_studio import tasks

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for k in (1, 2):
            zf.writestr(f"slide-{k:02d}.png", _png((1080, 1350)))
    outputs = {"long": (b"long-mp4", "mp4"), "short": (b"short-mp4", "mp4"), "images": (buf.getvalue(), "zip")}

    def fake(asset):
        return {k: v for k, v in outputs.items() if k in asset.parts}, {"slides_made": 2, "voice_used": "Test voice"}

    with patch.object(tasks, "render_pack", side_effect=fake) as m, patch.object(tasks, "_seconds", return_value=30.0):
        yield m


PACK = {"topic": "Retries", "caption": "Charged twice?", "hashtags": ["#backend"], "beats": [
    {"say": "Payment done. App says error. You retry.", "title": "Charged *twice*?", "short": True,
     "visual": {"type": "messages", "lines": ["₹499 debited | Coffee Co.", "! ₹499 debited | Coffee Co. | DUPLICATE"]}},
    {"say": "The reply got lost on the way back.", "title": "Not a *bug*", "visual": {"type": "flow", "lines": ["Client", "Server", "! reply lost"]}},
    {"say": "Run the demo.", "title": "One *demo*", "visual": {"type": "terminal", "lines": ["# ~/demo", "$ python demo.py", "1,000 payments"]}},
    {"say": "Send one key per payment. The server replays the saved reply.", "title": "Idempotency *key*", "short": True,
     "visual": {"type": "table", "lines": ["pay_1 | 200 OK", "* pay_2 | 200 OK (saved)"]}},
    {"say": "Comment KEY for the code.", "title": "Want the *code*?", "short": True, "visual": {"type": "comment", "lines": ["KEY"]}},
]}
