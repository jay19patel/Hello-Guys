"""Tests for Core platform features: jobs/queues, schedulers, health, audit log, team/roles, crypto, CSV, Quick Add."""

from types import SimpleNamespace

import dramatiq
from dramatiq.brokers.stub import StubBroker
import pytest
from django.urls import reverse

from core import audit, crypto, jobs, roles
from core.mixins import safe_csv_cell
from core.models import AuditLog, JobRunLog
from hello_guy_ai.models import Trigger

pytestmark = pytest.mark.django_db


def test_core_crypto_and_roles(django_user_model):
    token = "secret-value-123"
    enc = crypto.encrypt(token)
    assert enc != token
    assert crypto.decrypt(enc) == token

    u = django_user_model.objects.create_user("alice", password="Password123!")
    roles.set_role(u, roles.AGENT)
    assert roles.get_role(u) == roles.AGENT
    assert roles.has_role(u, roles.VIEWER)
    assert not roles.has_role(u, roles.ADMIN)


def test_dramatiq_middleware_records_success_and_failure():
    broker = StubBroker()
    jobs.install_dramatiq_middleware(broker)
    mw = next(m for m in broker.middleware if isinstance(m, jobs.CoreJobMiddleware))

    ok_msg = SimpleNamespace(actor_name="demo_ok", queue_name="default", message_id="m1", args=("x",), options={})
    mw.before_process_message(broker, ok_msg)
    mw.after_process_message(broker, ok_msg, result="done", exception=None)

    fail_msg = SimpleNamespace(actor_name="demo_fail", queue_name="default", message_id="m2", args=(), options={"retries": 2})
    mw.before_process_message(broker, fail_msg)
    mw.after_process_message(broker, fail_msg, exception=RuntimeError("boom"))

    ok_log = JobRunLog.objects.get(message_id="m1")
    fail_log = JobRunLog.objects.get(message_id="m2")
    assert ok_log.status == JobRunLog.Status.SUCCESS and ok_log.duration_ms is not None
    assert ok_log.params == {"args": ["x"], "kwargs": {}} and ok_log.result == "done"
    assert fail_log.status == JobRunLog.Status.FAILED and "RuntimeError: boom" in fail_log.error
    assert fail_log.retries == 2


def test_csv_formula_neutralization():
    assert safe_csv_cell("=CMD()") == "'=CMD()"
    assert safe_csv_cell("+123") == "'+123"
    assert safe_csv_cell("-123") == "'-123"
    assert safe_csv_cell("@SUM") == "'@SUM"
    assert safe_csv_cell("normal text") == "normal text"


def test_core_platform_views_and_permissions(client, django_user_model):
    viewer = django_user_model.objects.create_user("viewer", password="Password123!")
    roles.set_role(viewer, roles.VIEWER)
    client.force_login(viewer)

    for name in ("core:jobs", "core:schedulers", "core:health"):
        assert client.get(reverse(name)).status_code == 200
    assert client.get(reverse("core:users")).status_code == 403
    assert client.get(reverse("core:audit")).status_code == 403
    assert client.post(reverse("core:schedulers"), {"action": "run-now", "job_key": "due_followups"}).status_code == 403

    admin = django_user_model.objects.create_user("boss", password="Password123!")
    roles.set_role(admin, roles.ADMIN)
    client.force_login(admin)

    # Team & Roles create + role update
    res = client.post(
        reverse("core:users"),
        {"action": "create-user", "username": "dev1", "password": "Password123!", "role": roles.AGENT, "first_name": "Dev"},
    )
    assert res.status_code == 302
    assert roles.get_role(django_user_model.objects.get(username="dev1")) == roles.AGENT
    assert client.get(reverse("core:users")).status_code == 200

    # Schedulers: run-now + toggle cron trigger
    trig = Trigger.objects.create(
        name="Morning Digest",
        agent_id="sales_assistant",
        event=Trigger.Event.SCHEDULED,
        cron="0 9 * * *",
        prompt_template="Daily check",
        run_as=admin,
    )
    assert "Morning Digest" in client.get(reverse("core:schedulers")).content.decode()
    assert client.post(reverse("core:schedulers"), {"action": "toggle-trigger", "trigger_id": trig.pk}).status_code == 302
    trig.refresh_from_db()
    assert not trig.enabled
    assert client.post(reverse("core:schedulers"), {"action": "run-now", "job_key": "due_followups"}).status_code == 302
    assert JobRunLog.objects.filter(job_name="due_followups", status=JobRunLog.Status.SUCCESS).exists()

    # Audit Log + CSV exports
    audit.log_event(admin, app="core", action="manual_test", target_label="Check Audit", target_url="javascript:alert(1)")
    assert AuditLog.objects.filter(action="user_created").exists()
    bad_url_log = AuditLog.objects.get(action="manual_test")
    assert bad_url_log.safe_target_url == ""

    assert client.get(reverse("core:audit")).status_code == 200
    assert client.get(reverse("core:audit"), {"export": "csv"})["Content-Type"].startswith("text/csv")
    assert client.get(reverse("core:jobs"), {"export": "csv"})["Content-Type"].startswith("text/csv")
    assert client.get(reverse("core:notifications-page"), {"export": "csv"})["Content-Type"].startswith("text/csv")


def test_job_stale_recovery_pruning_and_redis_pool_reuse():
    from datetime import timedelta
    from django.utils import timezone

    p1 = jobs._redis_pool("redis://127.0.0.1:6379/0")
    p2 = jobs._redis_pool("redis://127.0.0.1:6379/0")
    assert p1 is p2

    old_running = JobRunLog.objects.create(
        job_name="stuck_job",
        queue="default",
        status=JobRunLog.Status.RUNNING,
        started_at=timezone.now() - timedelta(hours=3),
    )
    old_done = JobRunLog.objects.create(
        job_name="old_done",
        queue="default",
        status=JobRunLog.Status.SUCCESS,
        started_at=timezone.now() - timedelta(days=20),
    )
    assert jobs.fail_stale_job_logs(max_age_minutes=60) == 1
    old_running.refresh_from_db()
    assert old_running.status == JobRunLog.Status.FAILED

    assert jobs.prune_old_job_logs(days=14) == 1
    assert not JobRunLog.objects.filter(pk=old_done.pk).exists()
    assert JobRunLog.objects.filter(pk=old_running.pk).exists()


@pytest.mark.django_db
def test_module_specific_quick_add(client, django_user_model):
    admin = django_user_model.objects.create_superuser("qaadmin", "qa@example.com", "pw")
    roles.set_role(admin, roles.ADMIN)
    client.force_login(admin)

    # Module-specific Quick Add menus reflect each app's own sidebar/tables
    core_html = client.get(reverse("core:overview")).content.decode()
    assert "Core · Quick Add" in core_html
    assert "New Follow-up" in core_html
    assert "New Channel" in core_html

    crm_html = client.get(reverse("crm:overview")).content.decode()
    assert "CRM · Quick Add" in crm_html
    assert "New Customer" in crm_html
    assert "New Channel" not in crm_html

    cms_html = client.get(reverse("cms_studio:overview")).content.decode()
    assert "CMS Studio · Quick Add" in cms_html
    assert "New Blog Post" in cms_html

    pms_html = client.get(reverse("pms:projects")).content.decode()
    assert "Projects · Quick Add" in pms_html
    assert "New Project" in pms_html

    meta_html = client.get(reverse("dashboard")).content.decode()
    assert "Meta Inbox · Quick Add" in meta_html
    assert "AI Approvals" in meta_html

    ai_html = client.get(reverse("hello_guy_ai_analytics")).content.decode()
    assert "Hello Guy AI · Quick Add" in ai_html
    assert "New AI Chat" in ai_html

    google_html = client.get(reverse("google_workspace:overview")).content.decode()
    assert "Google Workspace · Quick Add" in google_html
    assert "Gmail &amp; Emails" in google_html


@pytest.mark.django_db
def test_workspace_briefs_custom_categories_auto_hooks_and_ai_tools(client, django_user_model, monkeypatch):
    from datetime import timedelta

    from django.contrib.contenttypes.models import ContentType
    from django.utils import timezone

    from core import ai_tools, briefs as core_briefs
    from core.models import Brief, BriefCategory, FollowUp
    from crm.models import Customer, Meeting, Opportunity
    from hello_guy_ai import ToolError
    from hello_guy_ai.models import Message, Run, Thread
    from hello_guy_ai.services.triggers import _archive_scheduled_run_brief
    from pms.models import Project

    admin = django_user_model.objects.create_superuser("briefadmin", "brief@example.com", "pw")
    viewer = django_user_model.objects.create_user("briefviewer", "bv@example.com", "pw")
    roles.set_role(admin, roles.ADMIN)
    roles.set_role(viewer, roles.VIEWER)

    # Creating a Customer automatically creates a Customer Onboarding brief;
    # Scheduling a Meeting automatically creates a Meeting Prep brief.
    cust = Customer.objects.create(name="Rohan Mehta", email="rohan@example.com", company="Acme Labs")
    assert Brief.objects.filter(target_object_id=str(cust.pk), category__name="Customer Onboarding").exists()

    opp = Opportunity.objects.create(customer=cust, title="AI CRM Rollout", estimated_value=150000)
    mtg = Meeting.objects.create(
        title="5 PM Product Demo",
        description="- Review AI Chat flow\n- Finalize commercial quote",
        customer=cust,
        opportunity=opp,
        start_at=timezone.now() + timedelta(hours=2),
        end_at=timezone.now() + timedelta(hours=3),
    )
    mtg_ct = ContentType.objects.get_for_model(Meeting)
    auto_prep = Brief.objects.get(target_content_type=mtg_ct, target_object_id=str(mtg.pk), source=Brief.Source.AUTO)
    assert auto_prep.category_name == "Meeting Prep"
    assert any("Review AI Chat flow" in s["step"] for s in auto_prep.next_plan)

    proj = Project.objects.create(name="Acme Portal Build", owner=admin, customer=cust)

    # Viewer can read but cannot create/mutate briefs or custom categories
    client.force_login(viewer)
    assert client.get(reverse("core:briefs")).status_code == 200
    assert client.get(reverse("core:brief-categories")).status_code == 200
    assert (
        client.post(reverse("core:brief-generate"), {"model": "crm.meeting", "object_id": str(mtg.pk)}).status_code
        == 403
    )

    # Custom user-defined BriefCategory + manual Brief via UI
    client.force_login(admin)
    assert (
        client.post(
            reverse("core:brief-categories"),
            {"action": "create", "name": "Investor Update", "color": "violet"},
        ).status_code
        == 302
    )
    assert BriefCategory.objects.filter(name="Investor Update").exists()

    manual_res = client.post(
        reverse("core:briefs"),
        {
            "action": "create",
            "title": "Q1 Runway Review",
            "new_category": "Board Deck",
            "app_scope": "core",
            "summary": "Cash runway healthy at 18 months",
            "key_points_text": "- Burn steady\n- Cloud spend down 12%",
            "next_plan_text": "- Share deck with advisors\n- Confirm Q2 hiring plan",
        },
    )
    assert manual_res.status_code == 302
    board_brief = Brief.objects.get(title="Q1 Runway Review")
    assert board_brief.category_name == "Board Deck"
    assert board_brief.source == Brief.Source.MANUAL

    # Universal 1-call helper create_brief usable anywhere
    quick = core_briefs.create_brief(
        "Launch Readiness Checklist",
        category="Release Ops",
        target=proj,
        key_points=["Staging verified"],
        next_plan=["Switch DNS", "Verify SSL"],
    )
    assert quick.category_name == "Release Ops"
    assert quick.target_object == proj

    # Meeting detail page renders Briefs card & 1-click manual generation works
    assert "Generate Meeting Prep Brief" in client.get(reverse("crm:meeting", args=[mtg.pk])).content.decode()
    res = client.post(reverse("core:brief-generate"), {"model": "crm.meeting", "object_id": str(mtg.pk)})
    assert res.status_code == 302
    prep = Brief.objects.filter(target_content_type=mtg_ct, target_object_id=str(mtg.pk), source=Brief.Source.MANUAL).first()
    assert prep is not None
    assert "Review AI Chat flow" in client.get(reverse("core:brief-detail", args=[prep.pk])).content.decode()

    # Toggle agenda checklist item + promote step into real Core FollowUp
    assert (
        client.post(reverse("core:brief-detail", args=[prep.pk]), {"action": "toggle-step", "step_index": "0"}).status_code
        == 302
    )
    prep.refresh_from_db()
    assert prep.next_plan[0]["done"] is True

    assert (
        client.post(
            reverse("core:brief-detail", args=[prep.pk]), {"action": "convert-followup", "step_index": "1"}
        ).status_code
        == 302
    )
    prep.refresh_from_db()
    fu_id = prep.next_plan[1]["followup_id"]
    assert fu_id and FollowUp.objects.filter(pk=fu_id, entity_type="core.brief").exists()
    assert prep.status == Brief.Status.ACTIONED

    # Generate Daily Brief + CSV export + Scheduler job registration
    sched_msg = jobs.run_scheduled_job("daily_brief", request_or_user=admin)
    assert "brief" in sched_msg.lower()
    assert any(r["key"] == "daily_brief" for r in jobs.scheduled_jobs_status())
    assert client.get(reverse("core:briefs"), {"export": "csv"})["Content-Type"].startswith("text/csv")

    # AI Assistant tools: save_brief & list_briefs (staff guard + persistence)
    save_fn = getattr(ai_tools.save_brief, "__wrapped__", ai_tools.save_brief)
    list_fn = getattr(ai_tools.list_briefs, "__wrapped__", ai_tools.list_briefs)

    monkeypatch.setattr(ai_tools, "current_context", lambda: SimpleNamespace(user=viewer, agent_id="", thread_id="", run_id=""))
    with pytest.raises(ToolError):
        save_fn(title="Blocked")

    monkeypatch.setattr(
        ai_tools,
        "current_context",
        lambda: SimpleNamespace(user=admin, agent_id="sales_assistant", thread_id="t-1", run_id="r-1"),
    )
    saved = save_fn(
        title="9 AM Pipeline Strategy",
        summary="2 deals ready to close this week",
        key_points=["Acme deal waiting final sign-off"],
        next_plan=["Send revised SOW today"],
        category="Custom AI Note",
        app_scope="crm",
        target_model="crm.opportunity",
        target_id=str(opp.pk),
    )
    assert saved["steps_saved"] == 1
    assert saved["category"] == "Custom AI Note"
    assert any(item["title"] == "9 AM Pipeline Strategy" for item in list_fn(app_scope="crm"))

    # Scheduled trigger output fallback auto-archives final message into Brief
    trig = Trigger.objects.create(
        name="9 AM Exec Digest",
        agent_id="ops_analyst",
        event=Trigger.Event.SCHEDULED,
        cron="0 9 * * *",
        prompt_template="Summarize",
        run_as=admin,
    )
    thread = Thread.objects.create(name="Cron run", assistant_id="ops_analyst", created_by=admin)
    run = Run.objects.create(thread=thread, trigger=trig, status=Run.Status.SUCCEEDED, source="trigger")
    Message.objects.create(thread=thread, run=run, role="assistant", content="Morning focus:\n- Close Acme deal\n- Unblock PMS sprint")
    _archive_scheduled_run_brief(trig, run)
    archived = Brief.objects.get(run_id=str(run.pk))
    assert archived.source == Brief.Source.SCHEDULED
    assert "Close Acme deal" in archived.notes

    # Verify hello_guy_scheduler tick() runs cleanly without NameErrors
    from hello_guy_ai.management.commands.hello_guy_scheduler import Command as SchedulerCommand

    seen_keys = set()

    class FakeRedis:
        def set(self, k, v, nx=False, ex=None):
            if nx and k in seen_keys:
                return False
            seen_keys.add(k)
            return True

        def get(self, k):
            return None

    class DummyActor:
        def send(self, *a, **kw):
            return None

    SchedulerCommand().tick(FakeRedis(), DummyActor(), DummyActor())





def test_job_list_and_detail_show_parameters_timing_and_target(client, django_user_model):
    from datetime import timedelta
    from django.utils import timezone

    from creative_studio.models import CreativeAsset

    admin = django_user_model.objects.create_superuser("jobadmin", "j@example.com", "pw")
    roles.set_role(admin, roles.ADMIN)
    client.force_login(admin)
    asset = CreativeAsset.objects.create(title="Launch reel", kind="video")
    now = timezone.now()
    ok = JobRunLog.objects.create(job_name="render_task", queue="creative_studio", status=JobRunLog.Status.SUCCESS,
                                  started_at=now - timedelta(seconds=95), finished_at=now, duration_ms=95000,
                                  params={"args": [asset.pk], "kwargs": {}}, result="Rendered")
    bad = JobRunLog.objects.create(job_name="render_task", queue="creative_studio", status=JobRunLog.Status.FAILED,
                                   started_at=now, error="Traceback: boom")

    assert jobs.human_duration(95000) == "1 min 35 s"
    assert jobs.describe_job(ok)["target_label"].startswith("Launch reel")

    html = client.get(reverse("core:jobs")).content.decode()
    assert reverse("core:job", args=[ok.pk]) in html and "Launch reel" in html and "1 min 35 s" in html

    html = client.get(reverse("core:job", args=[ok.pk])).content.decode()
    assert "Parameters" in html and f"{asset.pk}" in html and "Rendered" in html
    assert reverse("creative_studio:asset", args=[asset.pk]) in html
    assert reverse("core:job", args=[bad.pk]) in html  # other runs of the same job
    assert "Traceback: boom" in client.get(reverse("core:job", args=[bad.pk])).content.decode()
