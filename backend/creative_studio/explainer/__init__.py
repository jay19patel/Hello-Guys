"""Content pack renderer: one script of beats -> a long video (16:9), a short (9:16) and a carousel (4:5), all drawn by
the same HTML/GSAP component library (runtime.js + style.css) and rendered by HyperFrames.

A beat is {"say": narration, "title": on-screen headline, "visual": {"type", "lines"}, "short": bool, "mood": ...}.
Every visual is written as plain lines (easy for a small LLM and for people to edit); parse_visual() turns the lines
into what the runtime draws. Pure functions only: render.py does the voice, the HyperFrames calls and the mixing."""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIZES = {"long": (1920, 1080), "short": (1080, 1920), "post": (1080, 1350)}
SLIDE_S = 2.0  # carousel: one slide per 2 s of composition; the still is taken once everything has landed
MOODS = ("base", "sky", "dark")
THEMES = ("light", "dark")

# type -> (label for people, how to write its lines)
VISUALS = {
    "none": ("Headline only", "No visual: the headline fills the screen."),
    "terminal": ("Terminal", "# window title (optional), then lines; lines starting with $ are typed commands."),
    "question": ("Question card", "line 1: the question; line 2 (optional): small label, e.g. Interview · question 1"),
    "checklist": ("Checklist", "# title (optional); one item per line: ✓ good, ✕ bad, - neutral."),
    "status": ("AI working + steps", "line 1: status (e.g. Claude is designing…); then one step per line; = Deployed · live for the end badge."),
    "compare": ("Compare two sides", "line 1: Left title | Right title; then one row per line: left point | right point."),
    "flow": ("Flow diagram", "one box per line (2-4, e.g. Client, Server); ! reply lost  marks a failure."),
    "number": ("Big number", "line 1: the number (70%, 3x, ₹499; ! in front = bad); line 2: label. Only real numbers."),
    "grid": ("Dot grid", "line 1: total | marked (e.g. 1000 | 213); line 2: label. Only real numbers."),
    "table": ("Table / key-value", "# title (optional); one row per line: key | value; * in front highlights it."),
    "messages": ("Notifications", "one card per line: title | sub | BADGE; ! in front = alert (red)."),
    "comment": ("Comment CTA", "line 1: the keyword people comment, e.g. SKILL"),
    "words": ("Rotating words", "one short line per line, e.g. Not an editor. / Not a team. / Not a budget."),
    "file": ("File card", "line 1: file name (e.g. SKILL.md); then a few short lines of its content (optional)."),
    "menu": ("Dropdown / picker", "one option per line: title | sub | new; * in front = the one picked."),
    "screens": ("Wall of screens", "one label per line (e.g. Portfolios, Stores, Landing pages). Uses uploaded screenshots."),
    "device": ("Laptop with app", "line 1: app title; then rows shown in the app; > text = floating pill beside it. Uses an uploaded screenshot."),
    "brand": ("Logo reveal", "line 1: name; line 2: tagline (its last word is written in italic)."),
}
SHOT_TYPES = {"screens", "device"}  # visuals that show an uploaded screenshot when there is one


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.split("|")]


def _lines(raw) -> list[str]:
    if isinstance(raw, str):
        raw = raw.splitlines()
    return [" ".join(str(x).split())[:140] for x in (raw or []) if str(x).strip()][:12]


def _int(s: str) -> int | None:
    try:
        return int(float(re.sub(r"[^\d.]", "", s)))
    except ValueError:
        return None


def parse_visual(vtype: str, raw_lines, imgs: list[str] | None = None) -> dict | None:
    """The beat's visual as the runtime draws it, or None (headline only / nothing usable)."""
    lines, imgs = _lines(raw_lines), imgs or []
    if vtype not in VISUALS or vtype == "none":
        return None
    title = ""
    if lines and lines[0].startswith("# "):
        title, lines = lines[0][2:].strip(), lines[1:]
    d: dict = {"type": vtype}
    if vtype == "terminal":
        rows = [{"cmd": ln.startswith("$"), "text": ln.lstrip("$ ").strip() if ln.startswith("$") else ln} for ln in lines[:8]]
        d |= {"path": title or "~", "lines": rows}
        return d if rows else None
    if vtype == "question":
        return d | {"text": lines[0], "label": lines[1] if len(lines) > 1 else ""} if lines else None
    if vtype == "checklist":
        items = []
        for ln in lines[:6]:
            mark, text = "ok", ln
            if ln[:1] in "✓✔+":
                text = ln[1:].strip()
            elif ln[:1] in "✕✗×" or ln[:2].lower() == "x ":
                mark, text = "bad", ln[1:].strip()
            elif ln[:1] in "-•":
                mark, text = "dot", ln[1:].strip()
            if text:
                items.append({"mark": mark, "text": text})
        return d | {"title": title, "items": items} if items else None
    if vtype == "status":
        if not lines:
            return None
        done = next((ln[1:].strip() for ln in lines[1:] if ln.startswith("=")), "")
        return d | {"text": lines[0], "items": [ln for ln in lines[1:] if not ln.startswith("=")][:5], "done": done}
    if vtype == "compare":
        if not lines:
            return None
        head = _cells(lines[0]) + ["", ""]
        rows = [_cells(ln) + [""] for ln in lines[1:6]]
        return d | {"left": head[0] or "Before", "right": head[1] or "After",
                    "left_items": [r[0] for r in rows if r[0]], "right_items": [r[1] for r in rows if r[1]]}
    if vtype == "flow":
        nodes = [ln for ln in lines if not ln.startswith("!")][:4]
        fail = next((ln[1:].strip() for ln in lines if ln.startswith("!")), "")
        return d | {"nodes": nodes, "fail": fail} if len(nodes) >= 2 else None
    if vtype == "number":
        if not lines or not re.search(r"\d", lines[0]):
            return None
        bad = lines[0].startswith("!")
        return d | {"value": lines[0].lstrip("! ").strip()[:12], "label": lines[1] if len(lines) > 1 else "", "bad": bad}
    if vtype == "grid":
        if not lines:
            return None
        nums = [_int(c) for c in _cells(lines[0])]
        if len(nums) < 2 or not nums[0] or nums[1] is None:
            return None
        return d | {"total": min(1000, nums[0]), "marked": min(nums[0], nums[1]), "label": lines[1] if len(lines) > 1 else ""}
    if vtype == "table":
        rows = []
        for ln in lines[:6]:
            hit = ln.startswith("*")
            k, *v = _cells(ln.lstrip("* "))
            rows.append({"k": k, "v": v[0] if v else "", "hit": hit})
        return d | {"title": title, "rows": rows} if rows else None
    if vtype == "messages":
        items = []
        for ln in lines[:4]:
            alert = ln.startswith("!")
            c = _cells(ln.lstrip("! ")) + ["", ""]
            items.append({"title": c[0], "sub": c[1], "badge": c[2][:16], "alert": alert})
        return d | {"items": items} if items else None
    if vtype == "comment":
        text = (lines[0] if lines else "").strip("\"'“”") or "YES"
        return d | {"text": text[:24]}
    if vtype == "words":
        return d | {"items": lines[:6]} if lines else None
    if vtype == "file":
        return d | {"title": (lines[0] if lines else title) or "notes.md", "lines": lines[1:7]}
    if vtype == "menu":
        items = []
        for ln in lines[:5]:
            sel = ln.startswith("*")
            c = _cells(ln.lstrip("* ")) + ["", ""]
            items.append({"title": c[0], "sub": c[1], "sel": sel, "isnew": c[2].lower() == "new"})
        return d | {"items": items} if items else None
    if vtype == "screens":
        return d | {"items": lines[:6], "imgs": imgs}
    if vtype == "device":
        return d | {"title": (lines[0] if lines else title) or "Dashboard",
                    "rows": [ln for ln in lines[1:] if not ln.startswith(">")][:4],
                    "pills": [ln[1:].strip() for ln in lines if ln.startswith(">")][:2], "img": imgs[0] if imgs else ""}
    if vtype == "brand":
        return d | {"name": lines[0] if lines else "", "tagline": lines[1] if len(lines) > 1 else ""}
    return None


def item_texts(v: dict | None) -> list[str]:
    """One text per thing the visual reveals in turn: each gets a cue time (matched to the words when it is said)."""
    if not v:
        return []
    t = v["type"]
    if t == "terminal":
        return [x["text"] for x in v["lines"]]
    if t in ("checklist", "messages"):
        return [x.get("text") or x.get("title", "") for x in v["items"]]
    if t in ("status", "words", "screens"):
        return list(v["items"]) or [""]
    if t == "compare":
        return v["left_items"] + v["right_items"]
    if t == "flow":
        return v["nodes"]
    if t == "table":
        return [r["k"] for r in v["rows"]]
    if t == "device":
        return v["rows"]
    return [""]


def _norm(w: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", w.lower()) if c.isalnum() or unicodedata.category(c).startswith("M"))


def cues(texts: list[str], words: list[list], t0: float, t1: float) -> list[float]:
    """When each item appears: on the spoken word it names when we hear one, else spread evenly through the beat."""
    n = len(texts)
    if not n:
        return []
    span = max(0.6, (t1 - t0) * 0.72)
    even = [round(t0 + 0.15 + span * k / max(1, n), 3) for k in range(n)]
    out, pos, last = [], 0, t0
    heard = [(_norm(w), s) for w, s, *_ in words]
    for k, text in enumerate(texts):
        keys = {_norm(x) for x in re.split(r"[\s|/,.:;]+", text or "") if len(_norm(x)) >= 3}
        hit = next((j for j in range(pos, len(heard)) if heard[j][0] and any(heard[j][0].startswith(x[:6]) for x in keys)), None)
        t = heard[hit][1] if hit is not None else even[k]
        if hit is not None:
            pos = hit + 1
        t = min(max(t, last + (0.25 if k else 0)), t1 - 0.3)
        out.append(round(t, 3))
        last = t
    return out


def short_beats(beats: list[dict], max_words: int = 150) -> list[int]:
    """The beats the short keeps: the ones marked short (always the first and the last), else a pick of the hook,
    the beats with the strongest visuals and the call to action; trimmed to ~60 s of words."""
    n = len(beats)
    if n <= 3:
        return list(range(n))
    marked = [i for i, b in enumerate(beats) if b.get("short")]
    if not marked:
        strong = [i for i, b in enumerate(beats[1:-1], 1) if (b.get("visual") or {}).get("type") not in (None, "", "none")]
        marked = strong[:: max(1, len(strong) // 4)][:4]
    keep = sorted(set(marked) | {0, n - 1})
    words = lambda idx: sum(len(beats[i].get("say", "").split()) for i in idx)  # noqa: E731
    while words(keep) > max_words and len(keep) > 3:
        keep.pop(len(keep) // 2)  # drop from the middle: the hook and the call to action stay
    return keep


def post_beats(beats: list[dict], max_slides: int = 9) -> list[int]:
    """Carousel slides after the cover: beats with a visual (one idea each), then the last beat as the closing slide."""
    n = len(beats)
    middle = [i for i in range(1, n - 1) if (beats[i].get("visual") or {}).get("type") not in (None, "", "none")]
    middle = middle[: max_slides - 2] or list(range(1, n - 1))[: max_slides - 2]
    return middle + ([n - 1] if n > 1 else [])


def video_scenes(beats: list[dict], visuals: list[dict | None], timing: list[tuple[float, float, list]], topic: str) -> list[dict]:
    """Scenes for a video: beat i runs from its first spoken word to the next beat's (timing = (start, end, words))."""
    scenes = []
    for b, v, (start, end, words) in zip(beats, visuals, timing, strict=True):
        t0 = start + 0.5
        scenes.append({"start": round(start, 3), "end": round(end, 3), "kind": "beat", "kicker": topic.lower(),
                       "title": b.get("title") or "", "mood": b.get("mood") or "base", "visual": v,
                       "cues": cues(item_texts(v), words, t0, end)})
    return scenes


def post_scenes(title: str, hook: dict, steps: list[tuple[dict, dict | None]], topic: str) -> list[dict]:
    """Carousel: a cover, one slide per step ("STEP 01"…), and the closing slide; every motion lands within the slide."""
    def scene(k: int, kind: str, kicker: str, head: str, body: str, v: dict | None, mood: str = "base") -> dict:
        a = k * SLIDE_S
        return {"start": a, "end": a + SLIDE_S, "kind": kind, "kicker": kicker, "title": head, "body": body, "mood": mood,
                "visual": v, "cues": [round(a + 0.2 + 0.02 * j, 3) for j in range(len(item_texts(v)))]}

    cover_v = hook.get("_visual") if (hook.get("_visual") or {}).get("type") not in (None, "comment") else None
    out = [scene(0, "cover", topic, title, re.sub(r"\*", "", hook.get("title") or ""), cover_v)]
    for k, (beat, v) in enumerate(steps, 1):
        last = k == len(steps)
        kicker = "and that's it" if last and v and v["type"] == "comment" else f"step {k:02d}"
        mood = beat.get("mood") if beat.get("mood") == "dark" else "base"
        out.append(scene(k, "cta" if last else "step", kicker, beat.get("title") or "", beat.get("say") or "", v, mood))
    return out


def write_project(spec: dict, project: Path, gsap: Path, files: dict[str, Path]) -> Path:
    """A self-contained HyperFrames project: index.html (+ the pack JSON), runtime, styles, fonts, GSAP, pictures."""
    assets = project / "assets"
    (assets / "fonts").mkdir(parents=True, exist_ok=True)
    for f in (HERE / "fonts").glob("*.ttf"):
        shutil.copyfile(f, assets / "fonts" / f.name)
    shutil.copyfile(HERE / "runtime.js", assets / "runtime.js")
    shutil.copyfile(HERE / "style.css", assets / "style.css")
    shutil.copyfile(gsap, assets / "gsap.min.js")
    for name, src in files.items():
        shutil.copyfile(src, assets / name)
    w, h = SIZES[spec["format"]]
    data = json.dumps({**spec, "w": w, "h": h}, ensure_ascii=False).replace("</", "<\\/")
    (project / "index.html").write_text(f"""<!doctype html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width={w}, height={h}" />
<title>Content pack</title>
<link rel="stylesheet" href="assets/style.css" />
<style>html, body, #root {{ width: {w}px; height: {h}px; }}</style>
<script src="assets/gsap.min.js"></script>
</head>
<body class="t-{spec['theme']} f-{spec['format']}">
<div id="root" data-composition-id="root" data-start="0" data-duration="{spec['end']:.3f}" data-width="{w}" data-height="{h}" data-fps="30"></div>
<script>window.PACK = {data};</script>
<script src="assets/runtime.js"></script>
</body>
</html>
""", encoding="utf-8")
    (project / "hyperframes.json").write_text('{"$schema": "https://hyperframes.heygen.com/schema/hyperframes.json"}', encoding="utf-8")
    return project
