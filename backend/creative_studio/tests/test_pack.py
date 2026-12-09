"""Content packs: one script of beats -> long video, short and carousel (explainer runtime + HyperFrames)."""

import io
import zipfile

import pytest

from creative_studio import explainer as X, render
from creative_studio.models import CreativeAsset
from creative_studio.script import clean_script
from creative_studio.tests.conftest import PACK, pack_json

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


def make(script, **kw):
    return CreativeAsset.objects.create(kind="pack", format="landscape", title="Stop double charges", brief="b",
                                        script=clean_script("pack", script), status="draft", **kw)


def test_clean_pack_repairs_what_a_small_model_writes():
    out = clean_script("pack", {"topic": "T", "beats": [
        {"say": "  One   two. ", "title": "Hi", "visual": {"type": "Terminal", "lines": "$ ls\nfile.txt"}, "short": "true", "mood": "night"},
        {"voiceover": "Old key name.", "visual": {"type": "hologram", "lines": ["x"]}},
        {"say": "", "title": ""}, "junk"]})
    assert out["beats"] == [
        {"say": "One two.", "title": "Hi", "visual": {"type": "terminal", "lines": ["$ ls", "file.txt"]}, "short": True, "mood": "base"},
        {"say": "Old key name.", "title": "", "visual": {"type": "none", "lines": ["x"]}, "short": False, "mood": "base"}]
    with pytest.raises(ValueError):
        clean_script("pack", {"beats": []})


@pytest.mark.parametrize("vtype, lines, expected", [
    ("terminal", ["# ~/app", "$ npm test", "ok"], {"path": "~/app", "lines": [{"cmd": True, "text": "npm test"}, {"cmd": False, "text": "ok"}]}),
    ("checklist", ["✓ Fast", "✕ Slow", "- Maybe", "Plain"], {"title": "", "items": [
        {"mark": "ok", "text": "Fast"}, {"mark": "bad", "text": "Slow"}, {"mark": "dot", "text": "Maybe"}, {"mark": "ok", "text": "Plain"}]}),
    ("compare", ["Before | After", "slow | fast", " | cheap"], {"left": "Before", "right": "After", "left_items": ["slow"], "right_items": ["fast", "cheap"]}),
    ("flow", ["Client", "Server", "! lost"], {"nodes": ["Client", "Server"], "fail": "lost"}),
    ("number", ["!213", "charged twice"], {"value": "213", "label": "charged twice", "bad": True}),
    ("grid", ["1,000 | 213", "hit"], {"total": 1000, "marked": 213, "label": "hit"}),
    ("table", ["# keys", "a | 1", "* b | 2"], {"title": "keys", "rows": [{"k": "a", "v": "1", "hit": False}, {"k": "b", "v": "2", "hit": True}]}),
    ("messages", ["! Paid | twice | DUP"], {"items": [{"title": "Paid", "sub": "twice", "badge": "DUP", "alert": True}]}),
    ("menu", ["Opus | best | new", "* Sonnet | fast"], {"items": [{"title": "Opus", "sub": "best", "sel": False, "isnew": True},
                                                            {"title": "Sonnet", "sub": "fast", "sel": True, "isnew": False}]}),
    ("status", ["Designing…", "Layout", "= Live"], {"text": "Designing…", "items": ["Layout"], "done": "Live"}),
    ("device", ["App", "Inbox", "> I dropped it"], {"title": "App", "rows": ["Inbox"], "pills": ["I dropped it"], "img": "shot.png"}),
    ("comment", ["“SKILL”"], {"text": "SKILL"}),
])
def test_visual_lines_become_what_the_runtime_draws(vtype, lines, expected):
    assert X.parse_visual(vtype, lines, ["shot.png"]) == {"type": vtype, **expected}


@pytest.mark.parametrize("vtype, lines", [("none", ["x"]), ("flow", ["Only one"]), ("number", ["no digits"]), ("grid", ["lots"]),
                                          ("terminal", []), ("nonsense", ["x"])])
def test_unusable_visuals_fall_back_to_headline_only(vtype, lines):
    assert X.parse_visual(vtype, lines) is None


def test_items_appear_when_their_word_is_said_else_evenly():
    words = [["first", 1.0, 1.2], ["we", 1.3, 1.4], ["call", 2.0, 2.2], ["then", 2.5, 2.6], ["plan", 3.4, 3.6]]
    assert X.cues(["Call", "Plan", "Ship"], words, 1.0, 6.0) == [2.0, 3.4, pytest.approx(3.65, abs=0.4)]
    t = X.cues(["a", "b", "c"], [], 0.0, 4.0)
    assert t == sorted(t) and t[0] >= 0 and t[-1] < 4.0


def test_short_and_carousel_pick_beats():
    beats = clean_script("pack", PACK)["beats"]
    assert X.short_beats(beats) == [0, 3, 4]  # marked short (first and last always)
    unmarked = [{**b, "short": False} for b in beats]
    assert X.short_beats(unmarked)[0] == 0 and X.short_beats(unmarked)[-1] == 4
    assert X.post_beats(beats) == [1, 2, 3, 4]
    long_words = [{**b, "say": " ".join(["w"] * 60), "short": True} for b in beats]
    assert sum(len(long_words[i]["say"].split()) for i in X.short_beats(long_words)) <= 180  # trimmed toward ~60 s


def test_render_pack_makes_all_three_parts(remotion, voice):
    a = make(PACK, voice="clone:3", theme="dark")
    outputs, meta = render.render_pack(a)
    assert sorted(outputs) == ["images", "long", "short"] and meta == {"voice_used": "Chatterbox · Test voice", "slides_made": 5}
    assert voice == ["clone:3", "clone:3"]  # the long and the short each get a voice track
    projects = remotion["hyperframes_projects"]
    long, short, post = (pack_json(p["index_html"]) for p in projects)
    assert (long["format"], short["format"], post["format"]) == ("long", "short", "post") and long["theme"] == "dark"
    assert [s["title"] for s in long["scenes"]] == [b["title"] for b in PACK["beats"]]
    assert [s["title"] for s in short["scenes"]] == ["Charged *twice*?", "Idempotency *key*", "Want the *code*?"]
    assert long["scenes"][1]["visual"] == {"type": "flow", "nodes": ["Client", "Server"], "fail": "reply lost"}
    starts = [s["start"] for s in long["scenes"]]
    assert starts[0] == 0 and starts == sorted(starts) and long["end"] > starts[-1]
    assert all(s["start"] <= c <= s["end"] for s in long["scenes"] for c in s["cues"])
    assert [s["kicker"] for s in post["scenes"]] == ["Retries", "step 01", "step 02", "step 03", "and that's it"]
    assert post["scenes"][0]["title"] == "Stop double *charges*" and post["topbar"] == "Retries · 3 steps"
    assert len(projects[2]["snapshot"]) == 5
    names = zipfile.ZipFile(io.BytesIO(outputs["images"][0])).namelist()
    assert names == [f"slide-{k:02d}.png" for k in range(1, 6)]
    mix = " ".join(remotion["ffmpeg"][-1])
    assert "voice.wav" in mix and "whoosh" in mix  # a whoosh on every scene change


def test_render_pack_only_makes_what_is_switched_on(remotion, voice):
    a = make(PACK, make_long=False, make_images=False)
    outputs, _ = render.render_pack(a)
    assert list(outputs) == ["short"] and len(remotion["hyperframes_projects"]) == 1
    a.make_short = False
    with pytest.raises(render.RenderError, match="at least one part"):
        render.render_pack(a)


def test_screenshots_and_logo_go_into_the_pack(remotion, voice):
    from django.core.files.base import ContentFile

    from creative_studio.models import AssetImage
    from creative_studio.tests.conftest import _png

    script = {**PACK, "beats": [{"say": "Our app.", "title": "The *app*", "visual": {"type": "device", "lines": ["Inbox"]}}, *PACK["beats"]]}
    a = make(script, make_short=False, make_images=False)
    for slot in ("beat-0", "logo"):
        img = AssetImage(asset=a, slot=slot)
        img.file.save(f"{slot}.png", ContentFile(_png((1600, 1000))), save=True)
    render.render_pack(a)
    project = remotion["hyperframes_projects"][0]
    data = pack_json(project["index_html"])
    assert data["logo"] == "assets/logo.png" and data["scenes"][0]["visual"]["img"] == "assets/shot-0.png"
    assert {"shot-0.png", "logo.png", "runtime.js", "style.css", "gsap.min.js", "fonts/InstrumentSerif-Regular.ttf"} <= set(project["assets"])
