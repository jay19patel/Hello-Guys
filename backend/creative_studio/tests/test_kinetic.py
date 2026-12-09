"""Kinetic videos: the voice (Chatterbox / Edge, word times), the LLM design turned into a storyboard, and My voices."""

import io
import math
import struct
import wave
from pathlib import Path
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.roles import AGENT, set_role
from creative_studio import narrator
from creative_studio.kinetic import plan, storyboard
from creative_studio.kinetic.schema import Brand, VideoInfo
from creative_studio.models import CreativeAsset, StudioVoice

pytestmark = pytest.mark.django_db
SENTENCES = ["Still answering leads at midnight?", "Leads slip through.", "Meet Hello Guys.",
             "Every chat lands in one inbox, from WhatsApp to your website."]


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def agent(django_user_model):
    user = django_user_model.objects.create_user("agent", "a@t.com", "pw", is_staff=True)
    set_role(user, AGENT)
    return user


def tone(seconds: float, rate: int = 24000) -> bytes:
    """A WAV of a 220 Hz tone, loud enough to count as speech."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * 220 * i / rate)))
                               for i in range(int(seconds * rate))))
    return buf.getvalue()


# ---- voice ----------------------------------------------------------------------------------

def test_sentences_breathe_and_languages_are_told_apart():
    lines = narrator.sentences(["Still answering leads? Meet Hello Guys.", "", "Book a demo."])
    assert lines == [("Still answering leads?", 0.28), ("Meet Hello Guys.", 0.6), ("Book a demo.", 0.6)]
    assert [narrator.language_of(t) for t in ("Hello", "नमस्ते दोस्तों", "કેમ છો")] == ["en", "hi", "gu"]


def test_a_take_is_cut_where_its_sentence_ends():
    heard = [("Book", 0.1, 0.4), ("a", 0.4, 0.5), ("demo", 0.5, 0.9), ("and", 1.4, 1.6), ("more", 1.6, 2.0), ("stuff", 2.0, 2.4)]
    k, said, extra = narrator.sentence_end("Book a demo.", heard)
    assert heard[k][0] == "demo" and said > 0.9 and extra > 0.5  # it ran on after the sentence: babble
    frames = tone(2.5)[44:]
    cut, lead = narrator.trimmed(frames, heard, k)
    assert lead < 0.1 and len(cut) / 2 / narrator.RATE < 1.4  # cut just after "demo", not at 2.5 s


def test_heard_times_are_laid_onto_the_script_spelling():
    units = [{"text": "The AI replies in seconds.", "start": 0.0, "end": 1.5,
              "words": [["The", 0.0, 0.2], ["eye", 0.2, 0.4], ["replies", 0.4, 0.8], ["in", 0.8, 0.9], ["seconds.", 0.9, 1.5]]},
             {"text": "Book [now].", "start": 2.0, "end": 2.6, "words": []}]  # nothing heard: shared by length
    words = narrator.timed_words(units)
    assert [w.word for w in words] == ["The", "AI", "replies", "in", "seconds.", "Book", "now."]
    assert words[1].start == 0.2 and words[5].start == 2.0 and words[6].end == pytest.approx(2.6)


def test_a_cloned_voice_falls_back_to_edge_when_chatterbox_is_off():
    # With no cloned voice at all, Auto uses the built-in studio narrator (Andrew Multilingual for English).
    assert narrator.resolve_voice("", "Hello there") == ("edge", "en-US-AndrewMultilingualNeural")
    assert narrator.resolve_voice("", "नमस्ते दोस्तों") == ("edge", "hi-IN-SwaraNeural")
    assert narrator.resolve_voice("", "કેમ છો") == ("edge", "gu-IN-DhwaniNeural")

    v = StudioVoice.objects.create(name="Custom", is_default=True)
    with patch.object(narrator, "chatterbox_online", return_value=True):
        assert narrator.resolve_voice("", "Hello there") == ("chatterbox", v)
        assert narrator.resolve_voice(f"clone:{v.pk}", "કેમ છો")[0] == "edge"  # Chatterbox does not speak Gujarati
        assert narrator.resolve_voice("en-US-GuyNeural", "Hello") == ("edge", "en-US-GuyNeural")
    with patch.object(narrator, "chatterbox_online", return_value=False):
        engine, who = narrator.resolve_voice("", "Hello there")
        assert engine == "edge" and who == "en-US-AndrewMultilingualNeural"


def test_dual_engine_hyperframes_and_remotion_modes(remotion, voice):
    from creative_studio import render
    from creative_studio.script import clean_script

    script = clean_script("video", {
        "scenes": [
            {"beat": "hook", "voiceover": "Still answering leads at midnight?"},
            {"beat": "turn", "voiceover": "Meet Hello Guys."},
            {"beat": "cta", "voiceover": "Book a free demo today."},
        ]
    })
    with patch("hello_guy_ai.services.agents.complete_json", side_effect=RuntimeError("no model")):
        both_asset = CreativeAsset.objects.create(kind="video", format="story", title="Both", brief="b",
                                                  script=script, renderer=CreativeAsset.Renderer.BOTH)
        assert render.render_video(both_asset) == (b"mp4", "mp4")
        both_asset.refresh_from_db()
        assert both_asset.script["renderer_used"] == "HyperFrames + Remotion"
        assert len(remotion["hyperframes_projects"]) >= 1 and len(remotion["remotion_cmds"]) >= 1

        hf_asset = CreativeAsset.objects.create(kind="video", format="story", title="HF", brief="b",
                                                script=script, renderer=CreativeAsset.Renderer.HYPERFRAMES)
        before_remotion = len(remotion["remotion_cmds"])
        assert render.render_video(hf_asset) == (b"mp4", "mp4")
        hf_asset.refresh_from_db()
        assert hf_asset.script["renderer_used"] == "HyperFrames"
        assert len(remotion["remotion_cmds"]) == before_remotion  # Remotion not invoked in pure HyperFrames mode

        rem_asset = CreativeAsset.objects.create(kind="video", format="story", title="Rem", brief="b",
                                                 script=script, renderer=CreativeAsset.Renderer.REMOTION)
        before_hf = len(remotion["hyperframes_projects"])
        assert render.render_video(rem_asset) == (b"mp4", "mp4")
        rem_asset.refresh_from_db()
        assert rem_asset.script["renderer_used"] == "Remotion"
        assert len(remotion["hyperframes_projects"]) == before_hf  # HyperFrames not invoked in pure Remotion mode


def test_hyperframes_builder_generates_lint_clean_project(tmp_path):
    import subprocess
    from creative_studio.kinetic import hyperframes as hf, markup

    words = [
        plan.TimedWord(word="Hello", start=0.1, end=0.5),
        plan.TimedWord(word="world!", start=0.5, end=1.0),
    ]
    story = plan.auto_story([markup.Token(w.word) for w in words], words, 2, 8, False)
    info = VideoInfo(width=1080, height=1920, fps=30, duration_frames=1, brand=Brand(handle="@helloguys"))
    public = Path(__file__).resolve().parents[3] / "remotion" / "public"
    timeline = plan.plan(story, words, info, 2.0, public)
    hf_root = Path(__file__).resolve().parents[3] / "hyperframes"
    if not (hf_root / "node_modules" / ".bin" / "hyperframes").exists():
        pytest.skip("hyperframes node_modules not installed")
    proj = hf.build_project(timeline, public, tmp_path / "hf_proj", hf_root)
    assert (proj / "index.html").exists() and (proj / "assets" / "gsap.min.js").exists()
    cli = hf_root / "node_modules" / ".bin" / "hyperframes"
    lint = subprocess.run([str(cli), "lint", str(proj), "--json"], cwd=hf_root, capture_output=True, text=True, timeout=60)
    assert lint.returncode == 0, lint.stdout + lint.stderr


def test_narrate_with_edge_concatenates_sentences_with_word_times(tmp_path):
    with patch.object(narrator, "chatterbox_online", return_value=False), \
            patch.object(narrator, "_edge", side_effect=lambda texts, voice, work: [tone(1.0)[44:] for _ in texts]), \
            patch.object(narrator, "heard_words", return_value=[("Hello", 0.05, 0.5), ("there.", 0.5, 0.95)]):
        units, label = narrator.narrate(["Hello there. Hello there."], "", tmp_path / "v.wav")
    assert label.startswith("Microsoft Edge") and [u["text"] for u in units] == ["Hello there.", "Hello there."]
    assert units[1]["start"] > units[0]["end"] and units[1]["words"][0][1] >= units[1]["start"]
    with wave.open(str(tmp_path / "v.wav")) as w:
        assert w.getframerate() == 24000 and w.getnframes() / 24000 == pytest.approx(units[-1]["end"] + 0.6, abs=0.05)


# ---- storyboard -----------------------------------------------------------------------------

def test_design_becomes_a_storyboard_with_the_exact_words(remotion, settings):
    design = [
        {"sentences": [0], "bg": "black", "layout": "center_bracket", "emphasis": [{"word": "midnight", "style": "serif"}],
         "sticker": {"name": "moon", "word": "midnight"}, "tag": "step 01"},
        {"sentences": [1, 2], "bg": "black", "emphasis": [{"word": "slip", "style": "strike"}, {"word": "*Hello*", "style": "box"}]},
        {"sentences": [3], "visual": {"type": "checklist", "title": "Inbox", "rows": [
            {"label": "WhatsApp", "sub": "answered", "word": "WhatsApp"}, {"label": "Website", "word": "nowhere"}]}},
    ]
    story = storyboard.to_story(design, SENTENCES, set(), {"moon"})
    first, second, third = story
    assert first["content"][0] == {"hero": "Still answering leads at !!midnight?!!"}  # no step tag: no steps are counted
    assert first["content"][1]["sticker"] == "moon" and first["content"][1]["at"] == "@midnight"
    assert second["bg"] != "black" and second["content"][0] == {"lead": "Leads ~slip~ through."}
    assert second["content"][1] == {"hero": "Meet [Hello] Guys."}
    window = third["content"][-1]
    assert third["layout"] == "text_plus_window" and window["items"][0]["at"] == "@whatsapp" and "at" not in window["items"][1]
    info = VideoInfo(width=1080, height=1920, fps=30, duration_frames=1, brand=Brand(handle="@hg"))
    checked = plan.from_sentences(story, SENTENCES, info, Path(settings.STUDIO_REMOTION_DIR) / "public")
    assert " ".join(t.text for t in plan.script_of(checked)) == " ".join(SENTENCES)  # the planner accepts it as is


def test_a_broken_design_is_repaired_and_screens_are_never_lost():
    design = [{"sentences": [3, 3], "bg": "nope"}, "junk", {"sentences": [9]}]  # wrong numbers, a non-scene
    story = storyboard.to_story(design, SENTENCES, {"shot-1.png"}, set(), {"shot-1.png": 3})
    assert [s["sentences"] for s in story] == [[0, 1], [2], [3]]
    assert story[-1]["layout"] == "text_plus_window" and story[-1]["content"][-1]["image"] == "shot-1.png"
    assert story[-1]["content"][-1]["at"] == "@every"
    with pytest.raises(ValueError):
        storyboard.to_story([], SENTENCES, set(), set())


def test_without_an_llm_screenshots_still_get_scenes():
    with patch("hello_guy_ai.services.agents.complete_json", side_effect=RuntimeError("down")):
        assert storyboard.plan_storyboard(SENTENCES, vertical=True, style="kinetic", sticker_names=[], screens={},
                                          language="en") is None
        story = storyboard.plan_storyboard(SENTENCES, {"shot-2.png": 2}, vertical=True, style="kinetic",
                                           sticker_names=[], screens={"shot-2.png": "Inbox"}, language="en")
    assert any(e.get("image") == "shot-2.png" for s in story for e in s["content"])


def test_prompt_lists_stickers_screens_and_the_editorial_rules():
    text = storyboard.prompt(SENTENCES, vertical=False, style="editorial", sticker_names=["moon", "chat"],
                             screens={"shot-2.png": "Unified inbox"}, language="en")
    assert "moon, chat" in text and '"shot-2.png": Unified inbox' in text and "editorial look" in text
    assert "3\tEvery chat lands" in text and "widescreen" in text


# ---- My voices ------------------------------------------------------------------------------

def test_voices_page_clones_from_a_recording_with_consent(client, agent):
    client.force_login(agent)
    url = reverse("creative_studio:voices")
    with patch.object(narrator, "chatterbox_online", return_value=False):
        assert "Chatterbox is not running" in client.get(url).content.decode()
    sample = SimpleUploadedFile("me.wav", tone(12, 44100), content_type="audio/wav")
    client.post(url, {"action": "upload", "name": "Jay", "file": sample})
    assert not StudioVoice.objects.exists()  # no consent, no clone
    sample.seek(0)
    client.post(url, {"action": "upload", "name": "Jay", "file": sample, "consent": "1"})
    voice = StudioVoice.objects.get()
    assert voice.is_default  # the first voice speaks new videos
    with wave.open(voice.sample.path) as w:
        assert (w.getframerate(), w.getnchannels()) == (24000, 1) and 11 < w.getnframes() / 24000 <= 12.1
    short = SimpleUploadedFile("short.wav", tone(3, 44100))
    client.post(url, {"action": "upload", "name": "Short", "file": short, "consent": "1"})
    assert StudioVoice.objects.count() == 1  # too short to clone from

    a = CreativeAsset.objects.create(kind="video", title="t", brief="b", voice=f"clone:{voice.pk}",
                                     script={"scenes": [{"beat": "hook", "voiceover": "Hi."}]})
    html = client.get(reverse("creative_studio:asset", args=[a.pk])).content.decode()
    assert f'value="clone:{voice.pk}" selected' in html and "Jay (your default voice)" in html
    path = Path(voice.sample.path)
    client.post(url, {"action": "delete", "voice_id": voice.pk})
    a.refresh_from_db()
    assert a.voice == "" and not StudioVoice.objects.exists() and not path.exists()
