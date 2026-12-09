"""Creative Studio background jobs (queue "creative_studio"). Worker: `dramatiq hello_guy_ai.tasks.worker creative_studio.tasks`."""

import logging
import re
from pathlib import Path

import dramatiq
from django.core.files.base import ContentFile
from django.utils import timezone

from hello_guy_ai.tasks import actors as _broker  # noqa: F401  installs the Redis broker (tests keep their StubBroker)
from creative_studio.media import image_slots
from creative_studio.models import ContentIdea, CreativeAsset
from creative_studio.render import RENDERERS, RenderError, _seconds, render_pack
from creative_studio.research import research_ideas
from creative_studio.script import write_script

logger = logging.getLogger(__name__)
QUEUE = "creative_studio"


def _tell(asset: CreativeAsset, title: str, body: str = "") -> None:
    from core import notifications
    from core.roles import notify_team

    url = f"/creative-studio/{asset.pk}/"
    if asset.created_by_id:
        notifications.notify(asset.created_by, title, body=body, url=url, category="creative_studio")
    else:
        notify_team(title, body=body, url=url, category="creative_studio")


def _fail(asset: CreativeAsset, message: str) -> None:
    asset.status, asset.error = CreativeAsset.Status.FAILED, message[:2000]
    asset.save(update_fields=["status", "error", "updated_at"])
    if asset.autopilot:  # nobody is watching the page: say so
        _tell(asset, f"Content failed: {asset.title}", message[:300])


def missing_pictures(asset: CreativeAsset) -> list[dict]:
    """Recommended pictures a product video still lacks (other kinds never wait: they look fine without)."""
    if asset.kind != CreativeAsset.Kind.PRODUCT:
        return []
    have = set(asset.images.values_list("slot", flat=True))
    return [s for s in image_slots(asset) if s["recommended"] and s["slot"] not in have]


def _queue(asset: CreativeAsset, job: str, actor) -> None:
    """Mark the asset Queued and send the job. If the queue (Redis) cannot be reached, say so: a "Queued" asset
    with no job behind it would wait forever."""
    asset.status, asset.queued_for, asset.error = CreativeAsset.Status.QUEUED, job, ""
    asset.save(update_fields=["status", "queued_for", "error", "updated_at"])
    try:
        actor.send(asset.pk)
    except Exception as exc:
        logger.exception("Could not queue %s for asset %s", job, asset.pk)
        _fail(asset, f"Could not reach the job queue (Redis), so nothing was started: {exc}. Check that Redis and the "
                     "worker are running, then try again.")


def queue_script(asset: CreativeAsset) -> None:
    """Put "write the script" in the worker queue (status Queued until the worker starts it)."""
    _queue(asset, "script", write_script_task)


def queue_render(asset: CreativeAsset) -> None:
    _queue(asset, "render", render_task)


def queue_again(asset: CreativeAsset) -> None:
    """Restart a stuck job: the same step it was waiting for (the script when there is none yet)."""
    if not asset.stuck:
        raise ValueError("it is still working; wait until it finishes.")
    if asset.status == CreativeAsset.Status.RENDERING or (asset.queued_for == "render" and asset.script):
        queue_render(asset)
    else:
        queue_script(asset)


# ---- the review pipeline: idea → approved → script → render → review → approved / rework ------------------

def approve_idea(idea: ContentIdea, user, *, kind: str, fmt: str, title: str = "", angle: str = "") -> CreativeAsset:
    """Queue the content for an idea. Script and render then run by themselves and end in "Review pending"."""
    if idea.status != ContentIdea.Status.PENDING:
        raise ValueError("This idea was already reviewed.")
    kind = kind if kind in CreativeAsset.Kind.values else idea.kind
    fmt = CreativeAsset.Format.LANDSCAPE if kind == CreativeAsset.Kind.PACK else fmt if fmt in ("story", "portrait", "square", "landscape") else (
        CreativeAsset.Format.PORTRAIT if kind == CreativeAsset.Kind.IMAGE else CreativeAsset.Format.STORY)
    idea.title, idea.angle = (title.strip()[:200] or idea.title), (angle.strip()[:2000] or idea.angle)
    sources = "\n".join(f"- {s['title']} ({s['url']})" for s in idea.sources)
    brief = idea.angle + (f"\n\nWhy now: {idea.why}" if idea.why else "") + (f"\n\nInspired by:\n{sources}" if sources else "")
    asset = CreativeAsset.objects.create(kind=kind, format=fmt, title=idea.title, brief=brief[:4000], autopilot=True,
                                         created_by=user)
    idea.status, idea.asset, idea.reviewed_by, idea.reviewed_at = ContentIdea.Status.APPROVED, asset, user, timezone.now()
    idea.save()
    queue_script(asset)
    return asset


def request_rework(asset: CreativeAsset, feedback: str) -> None:
    """Send content back with notes: the script is rewritten with them and rendered again."""
    feedback = feedback.strip()[:2000]
    if not feedback:
        raise ValueError("Say what should change.")
    asset.feedback, asset.review, asset.autopilot = feedback, CreativeAsset.Review.REWORK, True
    asset.save(update_fields=["feedback", "review", "autopilot", "updated_at"])
    queue_script(asset)


def run_research(origin: str = ContentIdea.Origin.DAILY) -> str:
    from core.roles import notify_team

    ideas, notes = research_ideas(origin)
    if ideas:
        notify_team(f"{len(ideas)} new content idea{'s' if len(ideas) > 1 else ''} to review",
                    body=", ".join(i.title for i in ideas[:3]), url="/creative-studio/ideas/", category="creative_studio")
    return f"{len(ideas)} idea(s)" + (f"; {' '.join(notes)}" if notes else "")


def run_script(asset_id: int) -> None:
    asset = CreativeAsset.objects.get(pk=asset_id)
    asset.status, asset.queued_for = CreativeAsset.Status.SCRIPTING, ""  # the worker has picked it up
    asset.save(update_fields=["status", "queued_for", "updated_at"])
    try:
        asset.script = write_script(asset)
    except Exception as exc:  # no model, model down, or an answer we cannot use: tell the user, keep the brief
        logger.warning("Script for asset %s failed", asset_id, exc_info=True)
        return _fail(asset, f"Could not write the script: {exc}")
    if asset.autopilot:  # approved idea or rework: go straight on to rendering, unless it needs the user's screenshots
        missing = missing_pictures(asset)
        if missing:
            asset.status, asset.error = CreativeAsset.Status.DRAFT, ""
            asset.save(update_fields=["script", "status", "error", "updated_at"])
            _tell(asset, f"Add screenshots: {asset.title}",
                  f"{len(missing)} picture(s) would make it look like your real product: {', '.join(m['label'] for m in missing[:3])}. "
                  "Add them on the page, or render without.")
            return
        asset.save(update_fields=["script", "updated_at"])
        queue_render(asset)
        return
    asset.status, asset.error = CreativeAsset.Status.DRAFT, ""
    asset.save(update_fields=["script", "status", "error", "updated_at"])


def run_render(asset_id: int) -> None:
    asset = CreativeAsset.objects.get(pk=asset_id)
    asset.status, asset.queued_for = CreativeAsset.Status.RENDERING, ""
    asset.save(update_fields=["status", "queued_for", "updated_at"])
    name = re.sub(r"[^a-z0-9]+", "-", asset.title.lower()).strip("-")[:60] or "asset"
    try:
        if asset.kind == CreativeAsset.Kind.PACK:
            outputs, meta = render_pack(asset)
        else:
            outputs, meta = {"long": RENDERERS[asset.kind](asset)}, {}
    except RenderError as exc:
        return _fail(asset, str(exc))
    except Exception as exc:
        logger.exception("Render of asset %s failed", asset_id)
        return _fail(asset, f"Rendering failed: {exc}")
    for part, field in (("long", asset.output), ("short", asset.short_output), ("images", asset.images_output)):
        if part in outputs or asset.kind == CreativeAsset.Kind.PACK:
            field.delete(save=False)  # replace the previous render; a part switched off loses its old file
        if part in outputs:
            data, ext = outputs[part]
            suffix = f"-{part}" if asset.kind == CreativeAsset.Kind.PACK else ""
            field.save(f"{name}-{asset.pk}{suffix}.{ext}", ContentFile(data), save=False)
    if meta:
        asset.script = {**asset.script, **meta}
    asset.status, asset.error = CreativeAsset.Status.DONE, ""
    video = asset.preview_video
    asset.duration = _seconds(Path(video.path)) if video else None
    if asset.autopilot:
        asset.review = CreativeAsset.Review.PENDING
    asset.save(update_fields=["output", "short_output", "images_output", "script", "status", "error", "review", "duration",
                              "updated_at"])
    if asset.autopilot:
        _tell(asset, f"Ready for review: {asset.title}", "Approve it, or ask for a rework with your notes.")


# max_retries=0: a retry would bill the LLM / re-render twice for one click.
@dramatiq.actor(queue_name=QUEUE, max_retries=0, time_limit=5 * 60 * 1000)
def research_task(origin: str = ContentIdea.Origin.DAILY) -> None:
    run_research(origin)


@dramatiq.actor(queue_name=QUEUE, max_retries=0, time_limit=5 * 60 * 1000)
def write_script_task(asset_id: int) -> None:
    run_script(asset_id)


@dramatiq.actor(queue_name=QUEUE, max_retries=0, time_limit=60 * 60 * 1000)  # a pack renders up to three videos
def render_task(asset_id: int) -> None:
    run_render(asset_id)
