"""Skills (playbooks in prompts), pictures users attach, background music, and how renderers use them."""

import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.roles import ADMIN, AGENT, set_role
from creative_studio import render, tasks
from creative_studio.media import image_slots
from creative_studio.models import AssetImage, CreativeAsset, MusicTrack, StudioSkill
from creative_studio.script import clean_script, skill_for, write_script

pytestmark = pytest.mark.django_db

PRODUCT = {"product": "LeadPilot", "scenes": [
    {"type": "hook", "text": "Leads waiting?", "sub": [], "voiceover": "v"},
    {"type": "feature", "text": "Replies in seconds", "sub": ["AI answers"], "voiceover": "v"},
    {"type": "cta", "text": "Try it", "sub": ["Book a demo"], "voiceover": "v"}]}
PDF = {"title": "Guide", "sections": [{"heading": "Why", "body": "- One\n- Two"}, {"heading": "How", "body": "Text."}], "cta": "Call us"}


def png(size=(1600, 1000), color="#4f46e5", mode="RGB") -> SimpleUploadedFile:
    from PIL import Image

    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, "PNG")
    return SimpleUploadedFile("shot.png", buf.getvalue(), content_type="image/png")


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def agent(django_user_model):
    user = django_user_model.objects.create_user("agent", "a@t.com", "pw", is_staff=True)
    set_role(user, AGENT)
    return user


def make(kind, script, fmt="story", **kw):
    return CreativeAsset.objects.create(kind=kind, format=fmt, title="LeadPilot launch", brief="b", script=script, status="draft", **kw)


def attach(asset, slot, upload=None):
    image = AssetImage(asset=asset, slot=slot)
    image.file.save(f"{slot}.png", upload or png(), save=True)
    return image


def test_skills_go_into_the_prompt_and_can_be_overridden():
    assert "## Structure" in skill_for("product") and not skill_for("product").startswith("---")
    a = make("image", {})
    with patch("creative_studio.script.complete_json", return_value={"headline": "Hi"}) as llm:
        write_script(a)
    assert "<skill>" in llm.call_args.args[0] and "Poster carousel" in llm.call_args.args[0]
    StudioSkill.objects.create(kind="image", content="---\nname: x\n---\nAlways mention Ahmedabad.")
    assert skill_for("image") == "Always mention Ahmedabad."


def test_slots_per_kind():
    assert [s["slot"] for s in image_slots(make("product", clean_script("product", PRODUCT)))] == ["scene-1", "logo"]
    assert [s["slot"] for s in image_slots(make("image", {}))] == ["photo", "logo"]
    assert [s["slot"] for s in image_slots(make("pdf", clean_script("pdf", PDF), "a4"))] == ["logo", "section-0", "section-1"]


def test_upload_replace_and_reject_pictures(client, agent):
    a = make("product", clean_script("product", PRODUCT))
    client.force_login(agent)
    url = reverse("creative_studio:asset", args=[a.pk])
    assert "Add 2 pictures" in client.get(url).content.decode()
    client.post(url, {"action": "upload-image", "slot": "scene-1", "file": png()})
    folder = Path(AssetImage.objects.get().file.path).parent
    client.post(url, {"action": "upload-image", "slot": "scene-1", "file": png(color="#000000")})
    assert AssetImage.objects.count() == 1 and len(list(folder.iterdir())) == 1  # the replaced file is gone
    assert client.get(reverse("creative_studio:image", args=[a.pk, "scene-1"]))["Content-Type"] == "image/png"
    fake = SimpleUploadedFile("evil.png", b"<script>alert(1)</script>", content_type="image/png")
    client.post(url, {"action": "upload-image", "slot": "logo", "file": fake})
    client.post(url, {"action": "upload-image", "slot": "not-a-slot", "file": png()})
    assert list(AssetImage.objects.values_list("slot", flat=True)) == ["scene-1"]


def test_product_autopilot_waits_for_screenshots(agent):
    a = make("product", {}, autopilot=True, created_by=agent)
    with patch("creative_studio.script.complete_json", return_value=PRODUCT), patch.object(tasks.render_task, "send") as send:
        tasks.run_script(a.pk)
    a.refresh_from_db()
    assert (a.status, a.stage) == ("draft", "edit") and not send.called
    assert agent.global_notifications.filter(title__startswith="Add screenshots").exists()
    attach(a, "scene-1"), attach(a, "logo")
    with patch("creative_studio.script.complete_json", return_value=PRODUCT), patch.object(tasks.render_task, "send") as send:
        tasks.run_script(a.pk)
    assert send.called


def test_music_choice():
    from creative_studio import sounds

    a = make("video", {})
    with patch.object(sounds, "builtin_sound", side_effect=lambda n: Path(f"/builtin/{n}.mp3")):
        assert render.music_path(a) == Path("/builtin/music.mp3")
        track = MusicTrack(title="Upbeat", is_default=True)
        track.file.save("upbeat.mp3", SimpleUploadedFile("upbeat.mp3", b"ID3"), save=True)
        assert render.music_path(a) == Path(track.file.path)
        a.music = "builtin"
        assert render.music_path(a) == Path("/builtin/music.mp3")
        a.music = "none"
        assert render.music_path(a) is None


def test_video_props_carry_music_sfx_screens_and_logo(settings, tmp_path):
    from creative_studio import sounds

    root = tmp_path / "remotion"
    (root / "node_modules" / ".bin").mkdir(parents=True)
    (root / "node_modules" / ".bin" / "remotion").write_text("")
    settings.STUDIO_REMOTION_DIR = str(root)
    fake_sound = tmp_path / "s.mp3"
    fake_sound.write_bytes(b"ID3")
    a = make("product", clean_script("product", PRODUCT))
    attach(a, "scene-1"), attach(a, "logo")
    seen = {}

    def fake_run(cmd, **kw):
        if cmd[0] == "ffmpeg":  # the music loudness pass
            Path(cmd[-1]).write_bytes(b"ID3")
            return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()
        job = Path(next(c for c in cmd if c.startswith("--public-dir=")).split("=", 1)[1])
        seen["props"] = json.loads((job / "props.json").read_text())
        seen["files"] = sorted(p.name for p in job.iterdir())
        Path(cmd[4]).write_bytes(b"mp4")
        return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()

    with patch("hello_guy_ai.services.voice.synthesize_speech", return_value=b"ID3"), patch.object(render, "_seconds", return_value=1.0), \
            patch.object(sounds, "builtin_sound", return_value=fake_sound), patch.object(render.subprocess, "run", side_effect=fake_run):
        render.render_video(a)
    props = seen["props"]
    assert props["music"] == "music.mp3" and props["sfx"] is True and props["logo"] == "logo.png"
    assert props["scenes"][1]["shot"] == "shot-1.png" and "shot" not in props["scenes"][0]
    assert {"click.mp3", "whoosh.mp3", "music.mp3", "logo.png", "shot-1.png"} <= set(seen["files"])


def test_image_and_pdf_use_attached_pictures():
    from PIL import Image

    img = make("image", {"headline": "Hello there", "subtext": "s", "cta": "Go", "image_prompt": ""}, "square")
    attach(img, "photo", png((800, 1200), "#ff8800"))
    attach(img, "logo", png((400, 120), (255, 255, 255, 0), mode="RGBA"))
    data, _ = render.render_image(img)
    out = Image.open(io.BytesIO(data))
    assert out.size == (1080, 1080) and out.getpixel((540, 120))[0] > 150  # the orange photo is behind the text

    pdf = make("pdf", clean_script("pdf", PDF), "a4")
    attach(pdf, "logo"), attach(pdf, "section-1", png((1600, 900)))
    data, _ = render.render_pdf(pdf)
    assert data.startswith(b"%PDF") and data.count(b"/Subtype /Image") >= 2


def test_skills_page_admin_edits_agent_reads(client, agent, django_user_model):
    client.force_login(agent)
    url = reverse("creative_studio:skills")
    assert "SaaS product video" in client.get(url).content.decode()
    assert client.post(url, {"kind": "pdf", "content": "x"}).status_code == 403
    boss = django_user_model.objects.create_user("boss", "b@t.com", "pw", is_staff=True)
    set_role(boss, ADMIN)
    client.force_login(boss)
    client.post(url, {"kind": "pdf", "content": "Use British spelling."})
    assert skill_for("pdf") == "Use British spelling."
    client.post(url, {"kind": "pdf", "action": "reset"})
    assert not StudioSkill.objects.exists()


def test_music_page_upload_default_delete(client, agent):
    client.force_login(agent)
    url = reverse("creative_studio:music")
    with patch("creative_studio.views.check_music"):
        client.post(url, {"action": "upload", "title": "Upbeat", "file": SimpleUploadedFile("u.mp3", b"ID3")})
    track = MusicTrack.objects.get()
    assert track.is_default  # the first track becomes the default
    a = make("video", {}, music=str(track.pk))
    path = Path(track.file.path)
    client.post(url, {"action": "delete", "track_id": track.pk})
    a.refresh_from_db()
    assert a.music == "auto" and not MusicTrack.objects.exists() and not path.exists()
    with pytest.raises(ValueError):
        from creative_studio.media import check_music
        check_music(SimpleUploadedFile("notes.txt", b"hello"))
