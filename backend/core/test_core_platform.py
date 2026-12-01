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


def test_core_crypto_and_roles_reexports(django_user_model):
    from hello_guy_ai import crypto as ai_crypto
    from meta_connector import roles as meta_roles

    token = "secret-value-123"
    enc = crypto.encrypt(token)
    assert enc != token
    assert ai_crypto.decrypt(enc) == token

    u = django_user_model.objects.create_user("alice", password="Password123!")
    roles.set_role(u, roles.AGENT)
    assert meta_roles.get_role(u) == roles.AGENT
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


