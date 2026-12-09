"""Creative Studio: script cleaning, the renderers, background jobs and the pages."""

import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from django.urls import reverse

from core.roles import AGENT, VIEWER, set_role
from hello_guy_ai.exceptions import NotAllowed
from creative_studio import render, tasks
from creative_studio.tests.conftest import PACK, elements, spoken
from creative_studio.models import CreativeAsset
from creative_studio.script import clean_script

pytestmark = pytest.mark.django_db

VIDEO = {"scenes": [{"beat": "hook", "voiceover": "Still answering leads at midnight?"}, {"beat": "turn", "voiceover": ""},
                    {"beat": "cta", "voiceover": "Book a free demo today."}], "caption": "Try it", "hashtags": ["#ai", ""]}
IMAGE = {"headline": "AI that answers every lead", "subtext": "24/7 replies on WhatsApp and your website", "cta": "Book a demo",
         "image_prompt": "", "caption": "c", "hashtags": []}


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def agent(django_user_model):
    user = django_user_model.objects.create_user("agent", "a@t.com", "pw", is_staff=True)
    set_role(user, AGENT)
    return user


def asset(kind, script, fmt="story", **kw):
    return CreativeAsset.objects.create(kind=kind, format=fmt, title="Clinic bot", brief="b", script=script,
                                        status="draft", **kw)


def test_clean_script_trims_and_drops_empty_rows():
    out = clean_script("video", VIDEO)
    assert [x["voiceover"] for x in out["scenes"]] == ["Still answering leads at midnight?", "Book a free demo today."]
    assert out["hashtags"] == ["#ai"] and out["style"] == "kinetic"
    old = clean_script("video", {"scenes": [{"text": "Only on-screen text"}]})  # scripts from before kinetic
    assert old["scenes"] == [{"beat": "turn", "voiceover": "Only on-screen text"}]
    assert len(clean_script("pack", PACK)["beats"]) == 5
    with pytest.raises(ValueError):
        clean_script("pdf", {"sections": [{"heading": "Gone"}]})  # the PDF system was removed
    with pytest.raises(ValueError):
        clean_script("image", {"headline": ""})
    with pytest.raises(ValueError):
        clean_script("video", {"scenes": []})


def test_run_script_saves_draft_or_explains_failure():
    a = CreativeAsset.objects.create(kind="image", title="t", brief="b")
    with patch("creative_studio.script.complete_json", return_value=IMAGE):
        tasks.run_script(a.pk)
    a.refresh_from_db()
    assert a.status == "draft" and a.script["slides"][0]["title"] == IMAGE["headline"]
    with patch("creative_studio.script.complete_json", side_effect=NotAllowed("No default chat model.")):
        tasks.run_script(a.pk)
    a.refresh_from_db()
    assert a.status == "failed" and "No default chat model" in a.error and a.script  # the old script survives


@pytest.mark.parametrize("fmt, size", [("story", (1080, 1920)), ("square", (1080, 1080)), ("landscape", (1920, 1080))])
def test_image_render_has_the_right_size(fmt, size):
    from PIL import Image

    data, ext = render.render_image(asset("image", IMAGE, fmt))
    assert ext == "png" and Image.open(io.BytesIO(data)).size == size


def test_video_is_kinetic_every_spoken_word_on_screen_and_mixed(remotion, voice):
    a = asset("video", clean_script("video", VIDEO), voice="clone:7")
    with patch("hello_guy_ai.services.agents.complete_json", side_effect=RuntimeError("no model")):
        assert render.render_video(a) == (b"mp4", "mp4")
    timeline = remotion["props"]["timeline"]
    assert voice == ["clone:7"] and remotion["composition"] == "Kinetic"
    assert (timeline["video"]["width"], timeline["video"]["height"]) == (1080, 1920)
    assert spoken(timeline) == "Still answering leads at midnight? Book a free demo today.".split()
    assert timeline["scenes"][-1]["layout"] == "outro" and "fonts" in remotion["files"]
    mix = " ".join(remotion["ffmpeg"][-1])
    assert "voice.wav" in mix and "loudnorm=I=-14" in mix  # voice + sound effects, -14 LUFS
    a.refresh_from_db()
    assert a.script["voice_used"] == "Chatterbox · Test voice" and a.script["story_for"][0] == "Still answering leads at midnight?"


def test_video_without_remotion_fails_clearly(settings, tmp_path):
    settings.STUDIO_REMOTION_DIR = str(tmp_path / "missing")
    a = asset("video", clean_script("video", VIDEO))
    tasks.run_render(a.pk)
    a.refresh_from_db()
    assert a.status == "failed" and "npm ci" in a.error


def test_pages_create_edit_render_download_delete(client, agent, django_user_model, pack_render):
    client.force_login(agent)
    assert client.get(reverse("creative_studio:assets")).status_code == 200
    with patch.object(tasks.write_script_task, "send") as send:
        res = client.post(reverse("creative_studio:assets"), {"kind": "pack", "format": "story", "title": "Guide", "brief": "How we work",
                                                              "make_long": "on", "make_short": "on", "make_images": "on"})
    a = CreativeAsset.objects.get()
    assert (a.format, a.status, a.queued_for) == ("landscape", "queued", "script") and res.url == reverse("creative_studio:asset", args=[a.pk])
    send.assert_called_once_with(a.pk)
    assert client.post(reverse("creative_studio:asset", args=[a.pk]), {"action": "save-script"}).status_code == 302  # busy: refused
    a.status = "draft"
    a.save()

    url = reverse("creative_studio:asset", args=[a.pk])
    with patch.object(tasks.render_task, "send") as render_send:
        client.post(url, {"action": "save-script", "topic": "Our process", "theme": "dark", "make_long": "on", "make_short": "on",
                          "make_images": "on", "beat_say_0": "Call us first.", "beat_title_0": "Step *one*", "beat_vtype_0": "checklist",
                          "beat_vlines_0": "✓ Call\r\n✕ Wait", "beat_short_0": "on", "beat_mood_0": "sky",
                          "beat_say_1": "", "beat_title_1": "", "beat_vtype_1": "none", "beat_vlines_1": "", "then": "render"})
    a.refresh_from_db()
    assert a.script["beats"] == [{"say": "Call us first.", "title": "Step *one*", "visual": {"type": "checklist", "lines": ["✓ Call", "✕ Wait"]},
                                  "short": True, "mood": "sky"}] and (a.status, a.queued_for, a.theme) == ("queued", "render", "dark")
    render_send.assert_called_once_with(a.pk)
    assert "Our process" in client.get(url).content.decode()

    tasks.run_render(a.pk)
    a.refresh_from_db()
    assert a.script["slides_made"] == 2 and a.duration == 30.0
    html = client.get(url).content.decode()
    assert "Long video · 16:9" in html and "Short · 9:16" in html and "Carousel · 2 slides" in html
    for part, body in (("long", b"long-mp4"), ("short", b"short-mp4")):
        res = client.get(reverse("creative_studio:file", args=[a.pk]), {"part": part, "download": 1})
        assert res["Content-Type"] == "video/mp4" and "attachment" in res["Content-Disposition"] and b"".join(res.streaming_content) == body
    assert client.get(reverse("creative_studio:file", args=[a.pk]), {"part": "images"})["Content-Type"] == "application/zip"
    assert client.get(reverse("creative_studio:slide", args=[a.pk, 2]))["Content-Type"] == "image/png"

    with patch.object(tasks.render_task, "send"):  # switch the short off: its old file goes on the next render
        client.post(url, {"action": "save-script", "make_long": "on", "make_images": "on", "beat_say_0": "Call us first.",
                          "beat_vtype_0": "none", "then": "render"})
    tasks.run_render(a.pk)
    a.refresh_from_db()
    assert a.output and a.images_output and not a.short_output and a.parts == ["long", "images"]

    viewer = django_user_model.objects.create_user("viewer", "v@t.com", "pw")
    set_role(viewer, VIEWER)
    client.force_login(viewer)
    assert client.get(url).status_code == 200
    assert client.post(url, {"action": "delete"}).status_code == 403
    client.force_login(agent)
    a = CreativeAsset.objects.get()
    paths = [Path(a.output.path), Path(a.images_output.path)]
    client.post(url, {"action": "delete"})
    assert not CreativeAsset.objects.exists() and not any(p.exists() for p in paths)


def test_detail_page_works_when_the_creator_was_removed(client, agent):
    a = asset("image", IMAGE)  # created_by is None, like after the user is deleted
    client.force_login(agent)
    assert client.get(reverse("creative_studio:asset", args=[a.pk])).status_code == 200


def test_bulk_delete_removes_rendered_files(pack_render):
    a = asset("pack", clean_script("pack", PACK), "landscape")
    tasks.run_render(a.pk)
    a.refresh_from_db()
    paths = [Path(f.path) for f in (a.output, a.short_output, a.images_output)]
    assert all(p.exists() for p in paths)
    CreativeAsset.objects.all().delete()
    assert not any(p.exists() for p in paths)


def test_review_views_look_different_and_filter(client, agent):
    asset("image", IMAGE, review="pending")
    client.force_login(agent)
    url = reverse("creative_studio:assets")
    pending = client.get(url, {"review": "pending"}).content.decode()
    approved = client.get(url, {"review": "approved"}).content.decode()
    assert "Needs review" in pending and "Clinic bot" in pending and "new-title" not in pending
    assert "Nothing approved yet" in approved and "Clinic bot" not in approved
    assert "new-title" in client.get(url).content.decode()


def test_approved_is_my_ready_content_with_downloads(client, agent, pack_render):
    pack = asset("pack", clean_script("pack", PACK), "landscape")
    tasks.run_render(pack.pk)  # made from my own brief: no review step, so it counts as mine
    CreativeAsset.objects.filter(pk=pack.pk).update(title="My own brief")
    asset("image", IMAGE, review="pending")
    client.force_login(agent)
    html = client.get(reverse("creative_studio:assets"), {"review": "approved"}).content.decode()
    assert "My own brief" in html and "Clinic bot" not in html
    for part in ("long", "short", "images"):
        assert reverse("creative_studio:file", args=[pack.pk]) + f"?part={part}&download=1" in html


PRODUCT = {"product": "LeadPilot", "caption": "c", "hashtags": [], "scenes": [
    {"type": "hook", "voiceover": "Your leads are waiting."},
    {"type": "stat", "voiceover": "Twelve times faster."},
    {"type": "weird", "voiceover": "Replies in seconds.", "screen": "One *inbox*"},
    {"type": "cta", "voiceover": ""},
]}


def test_product_script_cleaning():
    out = clean_script("product", PRODUCT)
    assert out["product"] == "LeadPilot" and [x["type"] for x in out["scenes"]] == ["hook", "stat", "feature"]
    assert out["scenes"][2] == {"type": "feature", "voiceover": "Replies in seconds.", "screen": "One inbox"}


def test_product_video_shows_every_screenshot_when_it_is_said(remotion, voice):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from creative_studio.models import AssetImage
    from creative_studio.tests.conftest import _png

    a = asset("product", clean_script("product", PRODUCT), fmt="landscape")
    shot = AssetImage(asset=a, slot="scene-2")
    shot.file.save("s.png", SimpleUploadedFile("s.png", _png((1600, 900))), save=True)
    with patch("hello_guy_ai.services.agents.complete_json", return_value={"scenes": [{"sentences": [0, 1, 2], "bg": "blue"}]}):
        render.render_video(a)
    timeline = remotion["props"]["timeline"]
    assert (timeline["video"]["width"], timeline["video"]["height"]) == (1920, 1080) and "shot-2.png" in remotion["files"]
    [window] = elements(timeline, "ui_window")  # the design left it out: it goes on the scene that says the feature
    assert window["props"]["image"] == "shot-2.png" and window["start"] >= 0.6  # "Replies" opens the 3rd sentence


def test_product_editor_round_trip(client, agent):
    a = asset("product", {**clean_script("product", PRODUCT), "story": [{"sentences": [0]}], "story_for": ["x"]})
    client.force_login(agent)
    url = reverse("creative_studio:asset", args=[a.pk])
    html = client.get(url).content.decode()
    assert "Feature + screenshot" in html and "One inbox" in html and "Editorial" in html
    client.post(url, {"action": "save-script", "product": "LeadPilot Pro", "style": "editorial", "scene_type_0": "problem",
                      "scene_voiceover_0": "Sound familiar?", "scene_screen_0": ""})
    a.refresh_from_db()
    assert a.script["product"] == "LeadPilot Pro" and a.script["style"] == "editorial"
    assert a.script["scenes"] == [{"type": "problem", "voiceover": "Sound familiar?", "screen": ""}]
    assert a.script["story_for"] == ["x"]  # kept: render.py re-plans only when the words change
