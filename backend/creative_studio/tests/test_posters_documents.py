"""Poster carousels, slide views, the editors, the script prompts and the 40-50 s video brief."""

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from django.urls import reverse

from core.roles import AGENT, set_role
from creative_studio import render, tasks
from creative_studio.models import ContentIdea, CreativeAsset
from creative_studio.script import clean_script, write_script

pytestmark = pytest.mark.django_db

CAROUSEL = {"cta": "Book a demo", "slides": [
    {"type": "cover", "title": "5 signs your ERP is *slow*", "body": "Swipe to check."},
    {"type": "point", "title": "Reports need an *expert*", "body": "Every decision waits."},
    {"type": "stat", "title": "faster close", "value": "60%", "body": ""},
    {"type": "quote", "title": "Priya", "body": "Numbers just answer back."},
    {"type": "point", "title": "हिंदी में *पूछो*", "body": "ERP Copilot हिंदी समझता है।"},
    {"type": "cta", "title": "See it on *your* data", "body": "15 minutes."}]}


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def agent(django_user_model):
    user = django_user_model.objects.create_user("agent", "a@t.com", "pw", is_staff=True)
    set_role(user, AGENT)
    return user


def make(kind, script, fmt="portrait", **kw):
    return CreativeAsset.objects.create(kind=kind, format=fmt, title="ERP Copilot", brief="b", script=script, status="draft", **kw)


def test_carousel_renders_every_slide_as_a_poster(remotion):
    from PIL import Image

    from creative_studio.tests.conftest import elements, spoken

    data, ext = render.render_image(make("image", clean_script("image", CAROUSEL)))
    names = sorted(zipfile.ZipFile(io.BytesIO(data)).namelist())
    assert ext == "zip" and names == [f"slide-{i:02d}.png" for i in range(1, 7)]
    first = Image.open(io.BytesIO(zipfile.ZipFile(io.BytesIO(data)).read(names[0])))
    assert first.size == (1080, 1350)
    timeline = remotion["props"]["timeline"]
    pills = [e["props"]["label"] for e in elements(timeline, "tag_pill")]
    assert pills == ["swipe →", "02 / 06", "03 / 06", "04 / 06", "05 / 06", "06 / 06"]
    [counter] = elements(timeline, "chart")
    assert counter["props"]["kind"] == "number" and counter["props"]["items"][0]["value"] == 60
    assert counter["props"]["unit"] == "%"
    words = spoken(timeline)
    assert "“Numbers" in words and "Book" in words  # the quote, and the CTA button card
    styled = {w["text"]: w["style"] for s in timeline["scenes"] for e in s["elements"] if e["type"] == "text_line"
              for w in e["props"]["words"]}
    assert styled["slow"] == "highlight" and styled["expert"] == "bold"  # cover: highlight box; points: highlighter
    stills = [int(f) for f in remotion["frames"]]
    assert stills == sorted(stills) and len(stills) == 6  # one still per slide, each after its words landed


def test_old_single_images_still_render_as_one_poster(remotion):
    data, ext = render.render_image(make("image", {"headline": "Hello there", "subtext": "s", "cta": "Go"}, "square"))
    assert ext == "png"


def test_slide_views(client, agent, remotion):
    a = make("image", clean_script("image", CAROUSEL))
    tasks.run_render(a.pk)
    client.force_login(agent)
    html = client.get(reverse("creative_studio:asset", args=[a.pk])).content.decode()
    assert html.count("/slide/") >= 6 and "pdf" not in html.lower()
    assert client.get(reverse("creative_studio:slide", args=[a.pk, 6]))["Content-Type"] == "image/png"
    assert client.get(reverse("creative_studio:slide", args=[a.pk, 7])).status_code == 404


def test_prompts_follow_the_kind():
    pack = make("pack", {}, "landscape")
    beats = [{"say": " ".join(["word"] * 20), "title": "t", "visual": {"type": "none", "lines": []}}] * 10
    with patch("creative_studio.script.complete_json", return_value={"topic": "T", "beats": beats}) as llm:
        write_script(pack)
    prompt = llm.call_args.args[0]
    assert "long video (16:9)" in prompt and "- grid: Dot grid" in prompt and "Content pack" in prompt  # the visuals + the skill
    v = make("video", {}, "story")
    with patch("creative_studio.script.complete_json", return_value={"scenes": [{"beat": "hook", "voiceover": "b"}]}) as llm:
        write_script(v)
    assert "40-50 second" in llm.call_args.args[0] and "kinetic typography" in llm.call_args.args[0]


def test_editors_round_trip_slides_and_tables(client, agent):
    client.force_login(agent)
    img = make("image", clean_script("image", CAROUSEL))
    client.post(reverse("creative_studio:asset", args=[img.pk]), {
        "action": "save-script", "cta": "DM ERP", "slide_type_0": "cover", "slide_title_0": "New *cover*", "slide_body_0": "Body",
        "slide_value_0": "", "slide_type_1": "stat", "slide_title_1": "faster", "slide_body_1": "", "slide_value_1": "3x"})
    img.refresh_from_db()
    assert [sl["title"] for sl in img.script["slides"]] == ["New *cover*", "faster"] and img.script["cta"] == "DM ERP"



def test_create_and_approve_packs_and_posters(client, agent):
    client.force_login(agent)
    with patch.object(tasks.write_script_task, "send"):
        client.post(reverse("creative_studio:assets"), {"kind": "pack", "title": "Retries", "brief": "b", "theme": "dark",
                                                        "make_long": "on", "make_images": "on"})
        client.post(reverse("creative_studio:assets"), {"kind": "pack", "title": "Nothing on", "brief": "b"})  # refused
        client.post(reverse("creative_studio:assets"), {"kind": "image", "title": "Tips", "brief": "b"})
        idea = ContentIdea.objects.create(title="Requirements", angle="a", kind="pack")
        tasks.approve_idea(idea, agent, kind="pack", fmt="story")
    assert list(CreativeAsset.objects.order_by("pk").values_list("kind", "format", "theme", "make_long", "make_short", "make_images")) == [
        ("pack", "landscape", "dark", True, False, True), ("image", "portrait", "light", True, True, True),
        ("pack", "landscape", "light", True, True, True)]


def test_a_too_short_video_script_is_written_again_longer():
    short = {"scenes": [{"beat": "hook", "voiceover": "Still answering leads at midnight?"}]}
    longer = {"scenes": [{"beat": "proof", "voiceover": " ".join(["word"] * 20)}] * 5}
    with patch("creative_studio.script.complete_json", side_effect=[short, longer]) as llm:
        out = write_script(make("video", {}, "story"))
    assert llm.call_count == 2 and "only 5 spoken words" in llm.call_args.args[0]
    assert sum(len(x["voiceover"].split()) for x in out["scenes"]) == 100
