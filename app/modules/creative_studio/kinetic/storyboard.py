"""The LLM designs a kinetic video scene by scene: colours, layout, which words get emphasis, a sticker or a visual
(checklist, chat, number, product screenshot, ...) timed on a word. Python turns that design into storyboard scenes
with the exact words of the voiceover, so even a small local model cannot drop or reword what is said. The result is
checked again when the video is drawn (plan.from_sentences); when the design is missing or unusable the scenes are
planned by rule, so a video is never lost to it."""

import logging
from pathlib import Path
from typing import Any

from app.modules.creative_studio.kinetic import markup
from app.modules.creative_studio.kinetic.plan import BACKGROUNDS, marked
from app.modules.creative_studio.kinetic.transcribe import norm

log = logging.getLogger(__name__)

PROMPT = Path(__file__).with_name("storyboard.md")
EDITORIAL = ('- This video uses the editorial look (paper, serif, one yellow highlighter): bg "black" for a dark, dramatic '
             'beat and "beige" for the rest; prefer number, compare and checklist visuals to stickers; emphasis styles '
             '"bold", "box" and "serif" only.\n')
STYLES = {"bold": "bold", "box": "highlight", "highlight": "highlight", "strike": "strike", "accent": "accent",
          "serif": "serif"}
COLOURS = {"black", "orange", "blue", "beige", "crimson", "charcoal"}
# a step label only where the words count steps: small models put one on every scene otherwise
STEP_WORDS = {"step", "1", "2", "3", "4", "5"}
LAYOUTS = {"left_text": "left_text", "center_bracket": "center_bracket", "window": "text_plus_window"}


def stickers(assets: Path) -> list[str]:
    return sorted(p.stem for p in (assets / "stickers").glob("*.png"))


def prompt(sentences: list[str], *, vertical: bool, style: str, sticker_names: list[str], screens: dict[str, str],
           language: str) -> str:
    """`screens`: {file name in the render folder: what the screenshot shows}, for product videos."""
    shots = ""
    if screens:
        rows = "\n".join(f'      "{name}": {label}' for name, label in screens.items())
        shots = ('    {"type": "screen", "image": "<file name>", "title": "window title", "word": "..."}   a real product '
                 f"screenshot in an app window; use each once, on the scene it fits, with layout window:\n{rows}\n")
    text = (PROMPT.read_text(encoding="utf-8").replace("{stickers}", ", ".join(sticker_names))
            .replace("{screens}", shots).replace("{editorial}", EDITORIAL if style == "editorial" else ""))
    numbered = "\n".join(f"{i}\t{s}" for i, s in enumerate(sentences))
    return (f"{text}\nFormat: {'a vertical short (9:16)' if vertical else 'a widescreen video (16:9)'}. "
            f"Language of the words: {language}.\n\nThe sentences (number, text):\n{numbered}\n")


def plan_storyboard(
    sentences: list[str],
    screen_at: dict[str, int] | None = None,
    *,
    complete_json_fn: Any = None,
    **kw: Any,
) -> list[dict] | None:
    """Storyboard scenes from the LLM's design. When the LLM fails: plain two-sentence scenes if there are
    screenshots to show (they must not be lost), else None (the video then uses the rule-based plan)."""
    if complete_json_fn is None:
        if not screen_at:
            return None
        pairs = [{"sentences": list(range(i, min(len(sentences), i + 2)))} for i in range(0, len(sentences), 2)]
        return to_story(pairs, sentences, set(screen_at), set(), screen_at)

    try:
        design = complete_json_fn(prompt(sentences, **kw), timeout=180, temperature=0.5).get("scenes")
        return to_story(design, sentences, set(kw.get("screens") or {}), set(kw.get("sticker_names") or []), screen_at)
    except Exception as e:  # any failure only costs the designed plan
        log.warning("storyboard plan failed (%s); planning by rule", e)
    if not screen_at:
        return None
    pairs = [{"sentences": list(range(i, min(len(sentences), i + 2)))} for i in range(0, len(sentences), 2)]
    return to_story(pairs, sentences, set(screen_at), set(), screen_at)


def _groups(design: list[dict], n: int) -> list[tuple[dict, list[int]]]:
    """Each designed scene with the sentences it says. A design that skips, repeats or reorders sentences is repaired:
    its scenes keep their order and size and take the next sentences in turn; sentences left over get scenes of
    their own."""
    asked = [[i for i in (d.get("sentences") or []) if isinstance(i, int)] for d in design]
    if [i for g in asked for i in g] == list(range(n)):
        return list(zip(design, asked, strict=True))
    out, nxt = [], 0
    for d, g in zip(design, asked, strict=True):
        if nxt >= n:
            break
        size = max(1, min(3, len(g) or 1))
        out.append((d, list(range(nxt, min(n, nxt + size)))))
        nxt += size
    out += [({}, [i]) for i in range(nxt, n)]
    return out


def _anchor(word: Any, said: list[str]) -> str | None:
    """"@word" for the first word of the scene that matches (the planner needs the scene's own spelling)."""
    want = norm(str(word or ""))
    if not want:
        return None
    hit = next((w for w in said if norm(w) == want), None) or next((w for w in said if norm(w).startswith(want)), None)
    return f"@{norm(hit)}" if hit else None


def _rows(rows: Any, said: list[str], keys: tuple[str, ...] = ("label", "sub")) -> list[dict]:
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and str(r.get("label") or "").strip():
            item = {k: str(r[k])[:60] for k in keys if r.get(k)}
            if at := _anchor(r.get("word"), said):
                item["at"] = at
            out.append(item)
    return out[:5]


def _visual(v: Any, said: list[str], screens: set[str]) -> dict | None:
    """One designed visual as a storyboard entry, or None when it is not one we can draw."""
    if not isinstance(v, dict):
        return None
    kind, at = v.get("type"), _anchor(v.get("word"), said)
    entry: dict[str, Any] | None = None
    if kind == "checklist" and (rows := _rows(v.get("rows"), said)):
        entry = {"ui_window": "tools", "title": str(v.get("title") or "")[:40], "items": rows}
    elif kind == "list" and (rows := _rows(v.get("rows"), said, ("label", "icon"))):
        for r in rows:
            r["icon"] = "cross" if r.get("icon") == "cross" else "check"
        entry = {"list_reveal": {"items": rows}}
    elif kind == "chat" and v.get("text"):
        entry = {"ui_window": "chat", "title": str(v.get("title") or "AI assistant")[:40], "text": str(v["text"])[:80]}
        if at:
            entry["text_at"] = at
    elif kind == "typing" and v.get("text"):
        entry = {"typing": str(v["text"])[:50]}
    elif kind == "messages" and (rows := _rows(v.get("rows"), said)):
        entry = {"comment_bubbles": {"items": rows}}
    elif kind == "number" and isinstance(v.get("value"), int | float):
        item = {"label": str(v.get("label") or "")[:40] or " ", "value": v["value"], **({"at": at} if at else {})}
        entry = {"chart": "number", "title": str(v.get("label") or "")[:40], "unit": str(v.get("unit") or "")[:6],
                 "items": [item]}
    elif kind == "compare" and v.get("left") and v.get("right"):
        entry = {"compare": {"left": str(v["left"])[:30], "right": str(v["right"])[:30],
                             "left_items": _rows(v.get("left_rows"), said, ("label",)),
                             "right_items": _rows(v.get("right_rows"), said, ("label",))}}
    elif kind == "note" and (rows := _rows(v.get("rows"), said, ("label",))):
        entry = {"ui_window": "note", "title": str(v.get("title") or "")[:40], "items": rows}
    elif kind == "screen" and v.get("image") in screens:
        entry = {"ui_window": "app", "title": str(v.get("title") or "")[:40], "image": v["image"]}
    if entry is not None and at and "text_at" not in entry:
        entry["at"] = at
    return entry


def _lines(parts: list[str], emphasis: dict[str, str]) -> list[dict]:
    """The scene's sentences as lead / hero / sub lines with the designed emphasis on its words (at most two)."""
    left = dict(emphasis)

    def line(text: str) -> str:
        out = []
        for raw in text.split():
            w = raw.replace("!!", "!").translate(str.maketrans("", "", "*[]~{}|"))  # never a stray marker
            style = left.pop(norm(w), None) if norm(w) else None
            out.append(marked(markup.Token(w, style)) if style else w)
        return " ".join(out)

    if len(parts) == 1:
        return [{"hero": line(parts[0])}]
    if len(parts) == 2:
        first_short = len(parts[0].split()) <= 4
        return [{"lead" if first_short else "hero": line(parts[0])}, {"hero" if first_short else "sub": line(parts[1])}]
    return [{"lead": line(parts[0])}, {"hero": line(parts[1])}] + [{"sub": line(p), **({"clear": True} if i else {})}
                                                                  for i, p in enumerate(parts[2:])]


def to_story(design: Any, sentences: list[str], screens: set[str], sticker_names: set[str],
             screen_at: dict[str, int] | None = None) -> list[dict]:
    """The LLM's design as storyboard scenes ({"sentences": [...], "bg", "layout", "content": [...]}). `screen_at`
    ({screenshot file: sentence number}) puts every screenshot the design left out on the scene that says it."""
    if not isinstance(design, list) or not design:
        raise ValueError("no scenes in the design")
    scenes, last_bg = [], ""
    for k, (d, idx) in enumerate(_groups([x if isinstance(x, dict) else {} for x in design], len(sentences))):
        parts = [sentences[i] for i in idx]
        said = [w for p in parts for w in p.split()]
        emphasis = {}
        for e in (d.get("emphasis") or [])[:2]:
            if isinstance(e, dict) and norm(str(e.get("word") or "")) and e.get("style") in STYLES:
                emphasis.setdefault(norm(str(e["word"]).split()[0]), STYLES[e["style"]])
        content: list[dict] = []
        if isinstance(d.get("tag"), str) and d["tag"].strip() and STEP_WORDS & {norm(w) for w in said}:
            content.append({"tag_pill": {"label": d["tag"].strip()[:16], "color": "black", "text_color": "yellow"}})
        content += _lines(parts, emphasis)
        visual = _visual(d.get("visual"), said, screens)
        sticker = d.get("sticker") if isinstance(d.get("sticker"), dict) else {}
        if visual:
            content.append(visual)
        elif sticker.get("name") in sticker_names:
            content.append({"sticker": sticker["name"], "x": 0.68, "y": 0.35, "size": 1.3,
                            **({"at": at} if (at := _anchor(sticker.get("word"), said)) else {})})
        bg = d.get("bg") if d.get("bg") in COLOURS else BACKGROUNDS[k % len(BACKGROUNDS)]
        if bg == last_bg:  # never the same colour twice in a row
            bg = next(c for c in BACKGROUNDS if c != last_bg)
        layout = "text_plus_window" if visual else LAYOUTS.get(d.get("layout"), "left_text")
        if layout == "text_plus_window" and not visual:
            layout = "left_text"
        scene = {"sentences": idx, "bg": bg, "layout": layout, "content": content,
                 "transition": "crossfade" if bg == "black" and k else "cut"}
        if layout == "left_text" and isinstance(d.get("bg_word"), str) and 3 <= len(norm(d["bg_word"])) <= 7:
            scene["bg_word"] = norm(d["bg_word"])
        scenes.append(scene)
        last_bg = bg
    used = {str(e.get("image")) for sc in scenes for e in sc["content"] if "ui_window" in e}
    for name, i in (screen_at or {}).items():
        sc = next((x for x in scenes if i in x["sentences"]), None)
        if name in used or sc is None:
            continue
        first = sentences[i].split()[0] if sentences[i].split() else ""
        spoken = [e for e in sc["content"] if {"lead", "hero", "sub", "tag_pill"} & set(e)]  # its visual makes room
        shot = {"ui_window": "app", "title": "", "image": name, **({"at": a} if (a := _anchor(first, sentences[i].split())) else {})}
        sc.update(content=[*spoken, shot], layout="text_plus_window")
        sc.pop("bg_word", None)
    return scenes
