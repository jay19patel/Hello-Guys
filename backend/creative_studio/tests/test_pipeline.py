"""Research → idea review → queued content → content review → approve / rework."""

from unittest.mock import MagicMock, patch

import pytest
from django.urls import reverse

from core.models import GlobalNotification
from core.roles import AGENT, VIEWER, set_role
from creative_studio import research, tasks
from creative_studio.models import ContentIdea, CreativeAsset
from hello_guy_ai.models import AIConfig

pytestmark = pytest.mark.django_db

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>Clinics adopt WhatsApp bots</title><link>https://news.example/a</link><pubDate>Mon, 30 Nov 2026</pubDate><source url="x">ET</source></item>
<item><title>AI receptionists in India</title><link>https://news.example/b</link></item>
</channel></rss>"""


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def agent(django_user_model):
    user = django_user_model.objects.create_user("agent", "a@t.com", "pw", is_staff=True)
    set_role(user, AGENT)
    return user


def _resp(json=None, content=b""):
    r = MagicMock(content=content)
    r.json.return_value = json or {}
    return r


def test_fetch_news_parses_google_news_rss_and_widens_the_window():
    empty = b"<rss><channel></channel></rss>"
    with patch.object(research.requests, "get", side_effect=[_resp(content=empty), _resp(content=RSS)]) as get:
        items = research.fetch_news("clinic chatbot")
    assert "clinic+chatbot+when:7d" in get.call_args_list[0].args[0] and "when:30d" in get.call_args_list[1].args[0]
    assert items[0] == {"type": "news", "topic": "clinic chatbot", "title": "Clinics adopt WhatsApp bots",
                        "url": "https://news.example/a", "detail": "ET · Mon, 30 Nov 2026"}


def test_fetch_youtube_ranks_with_views_and_reports_api_errors():
    search = {"items": [{"id": {"videoId": "v1"}, "snippet": {"title": "Bot demo", "channelTitle": "TechIN"}}]}
    with patch.object(research.requests, "get", side_effect=[_resp(search), _resp({"items": [{"id": "v1", "statistics": {"viewCount": "12345"}}]})]):
        items = research.fetch_youtube("bots", "KEY")
    assert items[0]["url"] == "https://www.youtube.com/watch?v=v1" and items[0]["detail"] == "TechIN · 12,345 views"
    with patch.object(research.requests, "get", return_value=_resp({"error": {"message": "API key not valid"}})):
        with pytest.raises(RuntimeError, match="API key not valid"):
            research.fetch_youtube("bots", "BAD")


def test_gather_signals_survives_a_failing_source_and_uses_settings_topics():
    cfg = AIConfig.get_solo()
    cfg.research_topics = "clinic bots\nshop automation"
    cfg.save()
    with patch.object(research, "fetch_news", side_effect=[[{"type": "news"}], OSError("down")]):
        signals, notes = research.gather_signals()
    assert len(signals) == 1
    assert any("shop automation" in n for n in notes) and any("YouTube is off" in n for n in notes)


def test_research_ideas_saves_sources_and_skips_repeats():
    ContentIdea.objects.create(title="Old idea", angle="x")
    signals = [{"type": "news", "topic": "t", "title": "Clinics adopt bots", "url": "https://n/a", "detail": "ET"}]
    answer = {"ideas": [
        {"title": "Why clinics lose patients at night", "angle": "Hook…", "why": "Trend", "kind": "video", "format": "story", "sources": [0, 9]},
        {"title": "Old idea", "angle": "dup"},
        {"title": "Clinic bot checklist", "angle": "Points", "kind": "pack", "format": "story"},
        {"title": "Weird", "angle": "a", "kind": "podcast"},
    ]}
    with patch.object(research, "gather_signals", return_value=(signals, [])), \
            patch.object(research, "complete_json", return_value=answer) as llm:
        ideas, _ = research.research_ideas(ContentIdea.Origin.MANUAL)
    assert "Old idea" in llm.call_args.args[0]  # told not to repeat
    assert [i.title for i in ideas] == ["Why clinics lose patients at night", "Clinic bot checklist", "Weird"]
    assert ideas[0].sources == [{"type": "news", "title": "Clinics adopt bots", "url": "https://n/a", "detail": "ET"}]
    assert (ideas[1].kind, ideas[1].format) == ("pack", "story") and ideas[2].kind == "video"
    assert all(i.origin == "manual" and i.status == "pending" for i in ideas)


def test_full_pipeline_idea_to_review_to_rework(agent, pack_render):
    idea = ContentIdea.objects.create(title="Night patients", angle="Hook", why="Trend", kind="video",
                                      sources=[{"type": "news", "title": "T", "url": "https://n", "detail": ""}])
    with patch.object(tasks.write_script_task, "send") as script_send:
        asset = tasks.approve_idea(idea, agent, kind="pack", fmt="story")
    idea.refresh_from_db()
    assert idea.status == "approved" and idea.asset == asset and asset.autopilot and asset.format == "landscape"
    assert "Inspired by" in asset.brief and script_send.call_args.args == (asset.pk,)
    with pytest.raises(ValueError):
        tasks.approve_idea(idea, agent, kind="video", fmt="story")

    pack = {"topic": "Clinics", "beats": [{"say": " ".join(["word"] * 20), "title": "Why", "visual": {"type": "none"}}] * 9}
    with patch("creative_studio.script.complete_json", return_value=pack), patch.object(tasks.render_task, "send") as render_send:
        tasks.run_script(asset.pk)
    asset.refresh_from_db()
    assert (asset.status, asset.queued_for) == ("queued", "render") and render_send.call_args.args == (asset.pk,)  # straight on to render

    tasks.run_render(asset.pk)
    asset.refresh_from_db()
    assert (asset.status, asset.review) == ("done", "pending") and asset.output and asset.short_output and asset.images_output
    assert GlobalNotification.objects.filter(user=agent, title__startswith="Ready for review").exists()

    with patch.object(tasks.write_script_task, "send"):
        tasks.request_rework(asset, "Add our phone number")
    asset.refresh_from_db()
    assert (asset.review, asset.status, asset.queued_for, asset.feedback) == ("rework", "queued", "script", "Add our phone number")
    with patch("creative_studio.script.complete_json", return_value=pack) as llm, patch.object(tasks.render_task, "send"):
        tasks.run_script(asset.pk)
    assert "Add our phone number" in llm.call_args.args[0] and "<previous>" in llm.call_args.args[0]


def test_failed_autopilot_render_notifies(agent, settings, tmp_path):
    settings.STUDIO_REMOTION_DIR = str(tmp_path / "missing")
    asset = CreativeAsset.objects.create(kind="video", title="T", brief="b", autopilot=True, created_by=agent,
                                         script={"scenes": [{"text": "a", "voiceover": ""}]})
    tasks.run_render(asset.pk)
    assert GlobalNotification.objects.filter(user=agent, title__startswith="Content failed").exists()


def test_pages_find_approve_reject_review(client, agent, django_user_model):
    client.force_login(agent)
    url = reverse("creative_studio:ideas")
    assert client.get(url).status_code == 200
    with patch.object(tasks.research_task, "send") as send:
        client.post(url, {"action": "research"})
    send.assert_called_once_with("manual")
    assert "Researching…" in client.get(url).content.decode()  # banner until the worker picks it up

    keep, drop = (ContentIdea.objects.create(title=t, angle="a") for t in ("Keep", "Drop"))
    client.post(url, {"action": "reject", "idea_id": drop.pk})
    with patch.object(tasks.write_script_task, "send"):
        client.post(url, {"action": "approve", "idea_id": keep.pk, "kind": "image", "format": "square", "title": "Keep it"})
    asset = CreativeAsset.objects.get()
    assert (asset.kind, asset.format, asset.title) == ("image", "square", "Keep it")
    assert ContentIdea.objects.get(pk=drop.pk).status == "rejected"

    asset.status, asset.review = "done", "pending"
    asset.save()
    aurl = reverse("creative_studio:asset", args=[asset.pk])
    assert "Your review" in client.get(aurl).content.decode()
    assert client.post(aurl, {"action": "rework", "feedback": ""}).status_code == 302  # needs notes
    assert CreativeAsset.objects.get().review == "pending"
    client.post(aurl, {"action": "approve-content"})
    assert CreativeAsset.objects.get().review == "approved"

    viewer = django_user_model.objects.create_user("v", "v@t.com", "pw")
    set_role(viewer, VIEWER)
    client.force_login(viewer)
    assert client.post(url, {"action": "research"}).status_code == 403


def test_research_settings_and_scheduler_entry(client, django_user_model):
    from core.jobs import run_scheduled_job, scheduled_jobs_status

    client.force_login(django_user_model.objects.create_superuser("boss", password="pw"))
    client.post("/ai/settings/", {"action": "research", "research_topics": "a\n\nb", "youtube_api_key": "AIza123"})
    cfg = AIConfig.get_solo()
    assert cfg.research_topics == "a\nb" and cfg.youtube_api_key() == "AIza123" and "AIza123" not in cfg.youtube_api_key_encrypted
    assert research.research_topics() == ["a", "b"]
    assert any(r["key"] == "content_research" for r in scheduled_jobs_status())
    with patch.object(tasks.research_task, "send") as send:
        run_scheduled_job("content_research")
    send.assert_called_once_with("manual")


def test_stages_follow_the_worker(agent):
    idea = ContentIdea.objects.create(title="Stages", angle="a", kind="image")
    with patch.object(tasks.write_script_task, "send"):
        asset = tasks.approve_idea(idea, agent, kind="image", fmt="square")
    assert (asset.status, asset.stage) == ("queued", "script")
    image = {"headline": "Hello", "subtext": "", "cta": "", "image_prompt": ""}
    seen = []
    def peek(*a, **k):  # what the page would show while the LLM is working
        seen.append(CreativeAsset.objects.get(pk=asset.pk).status)
        return image
    with patch("creative_studio.script.complete_json", side_effect=peek), patch.object(tasks.render_task, "send"):
        tasks.run_script(asset.pk)
    asset.refresh_from_db()
    assert seen == ["scripting"] and (asset.status, asset.queued_for, asset.stage) == ("queued", "render", "render")
    tasks.run_render(asset.pk)
    asset.refresh_from_db()
    assert asset.stage == "review"


def test_production_strip_lists_queue_positions_and_stalls(client, agent):
    from datetime import timedelta

    from django.utils import timezone

    for t in ("First", "Second"):
        CreativeAsset.objects.create(kind="video", title=t, brief="b", status="queued", queued_for="script")
    CreativeAsset.objects.create(kind="pack", title="Broken", brief="b", status="failed", error="Remotion failed: boom")
    client.force_login(agent)
    html = client.get(reverse("creative_studio:production")).content.decode()
    assert "#1 in line" in html and "#2 in line" in html and "Failed · Remotion failed: boom" in html
    assert 'data-busy="1"' in html and "Nothing has started" not in html
    CreativeAsset.objects.filter(status="queued").update(updated_at=timezone.now() - timedelta(minutes=6))
    assert "Nothing has started for 5+ minutes" in client.get(reverse("creative_studio:production")).content.decode()
    assert 'id="production"' in client.get(reverse("creative_studio:ideas")).content.decode()
    CreativeAsset.objects.all().delete()
    assert 'data-busy=""' in client.get(reverse("creative_studio:production")).content.decode()  # polling stops


def test_a_job_that_never_reached_the_worker_is_stuck_and_can_be_queued_again(client, agent):
    from datetime import timedelta

    from django.utils import timezone

    orphan = CreativeAsset.objects.create(kind="video", title="Orphan", brief="b", status="queued", script={"scenes": []})
    assert CreativeAsset.objects.create(kind="video", title="New", brief="b").status == "draft"  # queued only when sent
    assert orphan.stuck  # queued, but no job was ever sent
    client.force_login(agent)
    url = reverse("creative_studio:asset", args=[orphan.pk])
    assert "never sent to the worker queue" in client.get(url).content.decode()
    with patch.object(tasks.write_script_task, "send") as send:
        client.post(url, {"action": "queue-again"})
    orphan.refresh_from_db()
    assert (orphan.status, orphan.queued_for, orphan.stuck) == ("queued", "script", False) and send.call_args.args == (orphan.pk,)

    with patch.object(tasks.render_task, "send"):
        client.post(url, {"action": "queue-again"})  # not stuck any more: refused, nothing sent twice
    CreativeAsset.objects.filter(pk=orphan.pk).update(status="rendering", updated_at=timezone.now() - timedelta(minutes=70))
    orphan.refresh_from_db()
    assert orphan.stuck  # the worker died mid-render
    with patch.object(tasks.render_task, "send") as send:
        tasks.queue_again(orphan)
    assert send.called


def test_queueing_without_redis_fails_with_a_reason():
    a = CreativeAsset.objects.create(kind="video", title="t", brief="b")
    with patch.object(tasks.write_script_task, "send", side_effect=ConnectionError("redis down")):
        tasks.queue_script(a)
    a.refresh_from_db()
    assert a.status == "failed" and "Redis" in a.error and "redis down" in a.error
