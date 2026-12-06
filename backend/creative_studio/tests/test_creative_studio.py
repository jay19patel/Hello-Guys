"""Creative Studio: script cleaning, the three renderers, background jobs and the pages."""

import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from django.urls import reverse

from core.roles import AGENT, VIEWER, set_role
from hello_guy_ai.exceptions import NotAllowed
from creative_studio import render, tasks
from creative_studio.models import CreativeAsset
from creative_studio.script import clean_script

pytestmark = pytest.mark.django_db

VIDEO = {"scenes": [{"text": "Hook", "voiceover": "Stop scrolling."}, {"text": "", "voiceover": ""}, {"text": "CTA", "voiceover": "Book now."}],
         "caption": "Try it", "hashtags": ["#ai", ""]}
IMAGE = {"headline": "AI that answers every lead", "subtext": "24/7 replies on WhatsApp and your website", "cta": "Book a demo",
         "image_prompt": "", "caption": "c", "hashtags": []}
PDF = {"title": "Clinic Chatbot", "subtitle": "One-pager", "cta": "Call us",
       "sections": [{"heading": "Why", "body": "Patients ask the same things.\n- Timings\n- Fees"}, {"heading": "", "body": ""}]}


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
    assert [s["text"] for s in out["scenes"]] == ["Hook", "CTA"] and out["hashtags"] == ["#ai"]
    assert len(clean_script("pdf", PDF)["sections"]) == 1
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


def test_pdf_render_and_job_saves_file():
    a = asset("pdf", clean_script("pdf", PDF), "a4")
    data, ext = render.render_pdf(a)
    assert ext == "pdf" and data.startswith(b"%PDF")
    tasks.run_render(a.pk)
    a.refresh_from_db()
    assert a.status == "done" and a.output.name.endswith(".pdf") and Path(a.output.path).exists()


def test_video_render_builds_props_from_voiceover_lengths(settings, tmp_path):
    root = tmp_path / "remotion"
    (root / "node_modules" / ".bin").mkdir(parents=True)
    (root / "node_modules" / ".bin" / "remotion").write_text("")
    settings.STUDIO_REMOTION_DIR = str(root)
    captured = {}

    def fake_run(cmd, **kw):
        if cmd[0] == "ffmpeg":  # the music loudness pass
            Path(cmd[-1]).write_bytes(b"ID3")
            return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()
        props = Path(next(c for c in cmd if c.startswith("--props=")).split("=", 1)[1])
        captured.update(json.loads(props.read_text()))
        Path(cmd[4]).write_bytes(b"mp4")
        return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()

    a = asset("video", clean_script("video", VIDEO), voice="hi-IN-SwaraNeural")
    fake_sound = tmp_path / "s.mp3"
    fake_sound.write_bytes(b"ID3")
    with patch("hello_guy_ai.services.voice.synthesize_speech", return_value=b"ID3") as tts, \
            patch("creative_studio.sounds.builtin_sound", return_value=fake_sound), \
            patch.object(render, "_seconds", return_value=2.0), patch.object(render.subprocess, "run", side_effect=fake_run):
        assert render.render_video(a) == (b"mp4", "mp4")
    assert tts.call_args.kwargs["voice"] == "hi-IN-SwaraNeural"
    assert [s["frames"] for s in captured["scenes"]] == [75, 75]  # (2.0s + 0.5s pause) x 30 fps
    assert captured["scenes"][0]["audio"] == "scene-0.mp3" and (captured["width"], captured["height"]) == (1080, 1920)


def test_video_without_remotion_fails_clearly(settings, tmp_path):
    settings.STUDIO_REMOTION_DIR = str(tmp_path / "missing")
    a = asset("video", clean_script("video", VIDEO))
    tasks.run_render(a.pk)
    a.refresh_from_db()
    assert a.status == "failed" and "npm ci" in a.error


def test_pages_create_edit_render_download_delete(client, agent, django_user_model):
    client.force_login(agent)
    assert client.get(reverse("creative_studio:assets")).status_code == 200
    with patch.object(tasks.write_script_task, "send") as send:
        res = client.post(reverse("creative_studio:assets"), {"kind": "pdf", "format": "story", "title": "Guide", "brief": "How we work"})
    a = CreativeAsset.objects.get()
    assert (a.format, a.status, a.queued_for) == ("a4", "queued", "script") and res.url == reverse("creative_studio:asset", args=[a.pk])
    send.assert_called_once_with(a.pk)
    assert client.post(reverse("creative_studio:asset", args=[a.pk]), {"action": "save-script"}).status_code == 302  # busy: refused
    a.status = "draft"
    a.save()

    url = reverse("creative_studio:asset", args=[a.pk])
    with patch.object(tasks.render_task, "send") as render_send:
        client.post(url, {"action": "save-script", "title": "Our process", "section_heading_0": "Step 1",
                          "section_body_0": "- Call\n- Plan", "section_heading_1": "", "section_body_1": "", "then": "render"})
    a.refresh_from_db()
    assert a.script["sections"] == [{"heading": "Step 1", "level": 1, "body": "- Call\n- Plan"}] and (a.status, a.queued_for) == ("queued", "render")
    render_send.assert_called_once_with(a.pk)
    assert "Our process" in client.get(url).content.decode()

    tasks.run_render(a.pk)
    res = client.get(reverse("creative_studio:file", args=[a.pk]), {"download": 1})
    assert res["Content-Type"] == "application/pdf" and "attachment" in res["Content-Disposition"]

    viewer = django_user_model.objects.create_user("viewer", "v@t.com", "pw")
    set_role(viewer, VIEWER)
    client.force_login(viewer)
    assert client.get(url).status_code == 200
    assert client.post(url, {"action": "delete"}).status_code == 403
    client.force_login(agent)
    path = Path(CreativeAsset.objects.get().output.path)
    client.post(url, {"action": "delete"})
    assert not CreativeAsset.objects.exists() and not path.exists()


def test_detail_page_works_when_the_creator_was_removed(client, agent):
    a = asset("image", IMAGE)  # created_by is None, like after the user is deleted
    client.force_login(agent)
    assert client.get(reverse("creative_studio:asset", args=[a.pk])).status_code == 200


def test_bulk_delete_removes_rendered_files():
    a = asset("pdf", clean_script("pdf", PDF), "a4")
    tasks.run_render(a.pk)
    path = Path(CreativeAsset.objects.get(pk=a.pk).output.path)
    CreativeAsset.objects.all().delete()
    assert not path.exists()


def test_review_views_look_different_and_filter(client, agent):
    asset("image", IMAGE, review="pending")
    client.force_login(agent)
    url = reverse("creative_studio:assets")
    pending = client.get(url, {"review": "pending"}).content.decode()
    approved = client.get(url, {"review": "approved"}).content.decode()
    assert "Needs review" in pending and "Clinic bot" in pending and "new-title" not in pending
    assert "Nothing approved yet" in approved and "Clinic bot" not in approved
    assert "new-title" in client.get(url).content.decode()


def test_approved_is_my_ready_content_with_downloads(client, agent):
    pdf = asset("pdf", clean_script("pdf", PDF), "a4")
    tasks.run_render(pdf.pk)  # made from my own brief: no review step, so it counts as mine
    CreativeAsset.objects.filter(pk=pdf.pk).update(title="My own brief")
    asset("image", IMAGE, review="pending")
    client.force_login(agent)
    html = client.get(reverse("creative_studio:assets"), {"review": "approved"}).content.decode()
    assert "My own brief" in html and "Clinic bot" not in html
    assert reverse("creative_studio:file", args=[pdf.pk]) + "?download=1" in html


PRODUCT = {"product": "LeadPilot", "caption": "c", "hashtags": [], "scenes": [
    {"type": "hook", "text": "Leads waiting?", "sub": ["Fix it today"], "voiceover": "Your leads are waiting."},
    {"type": "stat", "text": "faster replies", "value": "12x", "sub": [], "voiceover": "Twelve times faster."},
    {"type": "weird", "text": "Unknown type", "sub": "line one\nline two", "voiceover": ""},
]}


def test_product_script_cleaning():
    out = clean_script("product", PRODUCT)
    assert out["product"] == "LeadPilot" and [s["type"] for s in out["scenes"]] == ["hook", "stat", "feature"]
    assert out["scenes"][1]["value"] == "12x" and out["scenes"][2]["sub"] == ["line one", "line two"]


def test_product_video_uses_the_product_composition(settings, tmp_path):
    root = tmp_path / "remotion"
    (root / "node_modules" / ".bin").mkdir(parents=True)
    (root / "node_modules" / ".bin" / "remotion").write_text("")
    settings.STUDIO_REMOTION_DIR = str(root)
    seen = {}

    def fake_run(cmd, **kw):
        if cmd[0] == "ffmpeg":  # the music loudness pass
            Path(cmd[-1]).write_bytes(b"ID3")
            return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()
        seen["composition"] = cmd[3]
        seen["props"] = json.loads(Path(next(c for c in cmd if c.startswith("--props=")).split("=", 1)[1]).read_text())
        Path(cmd[4]).write_bytes(b"mp4")
        return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()

    a = asset("product", clean_script("product", PRODUCT), fmt="landscape")
    fake_sound = tmp_path / "s.mp3"
    fake_sound.write_bytes(b"ID3")
    with patch("hello_guy_ai.services.voice.synthesize_speech", return_value=b"ID3"), \
            patch("creative_studio.sounds.builtin_sound", return_value=fake_sound), \
            patch.object(render, "_seconds", return_value=1.0), patch.object(render.subprocess, "run", side_effect=fake_run):
        render.render_video(a)
    props = seen["props"]
    assert seen["composition"] == "Product" and props["product"] == "LeadPilot" and (props["width"], props["height"]) == (1920, 1080)
    assert props["scenes"][1] == {"text": "faster replies", "audio": "scene-1.mp3", "frames": 75, "type": "stat", "sub": [], "value": "12x"}
    assert props["scenes"][2]["frames"] == 75  # no voiceover: still long enough to animate


def test_product_editor_round_trip(client, agent):
    a = asset("product", clean_script("product", PRODUCT))
    client.force_login(agent)
    url = reverse("creative_studio:asset", args=[a.pk])
    html = client.get(url).content.decode()
    assert "line one\nline two" in html and "Customer quote" in html
    client.post(url, {"action": "save-script", "product": "LeadPilot Pro", "scene_type_0": "problem", "scene_text_0": "Slow replies",
                      "scene_sub_0": "Lost leads\nAngry customers", "scene_value_0": "", "scene_voiceover_0": "Sound familiar?"})
    a.refresh_from_db()
    assert a.script["product"] == "LeadPilot Pro"
    assert a.script["scenes"] == [{"type": "problem", "text": "Slow replies", "sub": ["Lost leads", "Angry customers"],
                                   "value": "", "voiceover": "Sound familiar?"}]
