"""Regression tests for Core, CMS, CRM, Google Workspace, Meta, and PMS hardening fixes."""

import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from redis.exceptions import ResponseError

from core import follow_ups as core_followups, jobs
from core.mixins import safe_csv_cell
from core.roles import AGENT, ADMIN, VIEWER, set_role
from crm import services as crm_services
from crm.models import Customer, Meeting, Opportunity, Service
from google_workspace import services as google
from google_workspace.models import GoogleAccount
from hello_guy_ai.core.runtime import ToolContext, registered_tools, tool_context
from pms.models import Project, Task

pytestmark = pytest.mark.django_db


def test_safe_csv_cell_blocks_leading_whitespace_and_newline_formulas():
    assert safe_csv_cell(" =1+1").startswith("'")
    assert safe_csv_cell("\n=CMD()").startswith("'")
    assert safe_csv_cell("normal text") == "normal text"


def test_inspect_queues_uses_zcard_for_dlq(monkeypatch):
    fake_redis = MagicMock()
    fake_redis.llen.side_effect = lambda key: (_ for _ in ()).throw(ResponseError("WRONGTYPE")) if key.endswith(".XQ") else 2
    fake_redis.zcard.return_value = 3
    monkeypatch.setattr(jobs, "_redis_client", lambda: fake_redis)
    res = jobs.inspect_queues()
    assert res["redis_ok"] is True
    assert res["queues"][0]["pending"] == 2
    assert res["queues"][0]["failed"] == 3


def test_notification_mark_read_rejects_malformed_json_and_booleans(client, django_user_model):
    u = django_user_model.objects.create_user("bell_u", password="pw")
    client.force_login(u)
    bad_json = client.post(reverse("core:notifications-read"), data="{not-json", content_type="application/json")
    assert bad_json.status_code == 400
    bool_ids = client.post(reverse("core:notifications-read"), data=json.dumps({"ids": [True]}), content_type="application/json")
    assert bool_ids.status_code == 400


def test_cms_agent_cannot_delete_and_comment_redirect_is_safe(client, django_user_model):
    from cms.models import BlogComment, BlogPost

    agent = django_user_model.objects.create_user("cms_agent", password="pw")
    set_role(agent, AGENT)
    post = BlogPost.objects.create(title="Hello", slug="hello", content="body", is_published=True)
    comment = BlogComment.objects.create(post=post, author_name="User", author_hash="abc", text="hi")
    client.force_login(agent)

    res_del = client.post(reverse("cms_studio:blog-list"), {"action": "delete", "id": str(post.pk)})
    assert res_del.status_code == 403
    assert BlogPost.objects.filter(pk=post.pk).exists()

    res_redir = client.post(
        reverse("cms_studio:comments"),
        {"action": "toggle", "id": str(comment.pk), "next": "https://evil.example/steal"},
    )
    assert res_redir.status_code == 302
    assert res_redir.url == reverse("cms_studio:comments")


def test_lead_api_does_not_backfill_existing_customer_blank_fields(client):
    existing = Customer.objects.create(name="Rohan", email="rohan@example.com", phone="")
    res = client.post(
        "/crm/api/leads/",
        {"name": "Attacker", "email": "rohan@example.com", "phone": "+19998887777", "message": "Spoofed lead message"},
        content_type="application/json",
    )
    assert res.status_code == 201
    existing.refresh_from_db()
    assert existing.phone == ""


def test_sales_assistant_has_customer_id_and_crm_services(django_user_model):
    admin = django_user_model.objects.create_user("crm_boss", password="pw")
    set_role(admin, ADMIN)
    Customer.objects.create(name="Acme Customer", email="c@acme.io")
    Service.objects.create(name="Custom AI")
    tools = registered_tools()
    with tool_context(ToolContext(user=admin, agent_key="sales_assistant")):
        customers = json.loads(tools["list_customers"].call({}))
        crm_services_list = json.loads(tools["list_crm_services"].call({}))
    assert customers[0]["id"] and customers[0]["customer_id"] == customers[0]["id"]
    assert crm_services_list[0]["name"] == "Custom AI"


def test_crm_transcript_api_validation_and_customer_create_bad_thread(client, django_user_model):
    admin = django_user_model.objects.create_user("crm_admin2", password="pw")
    set_role(admin, ADMIN)
    client.force_login(admin)

    start = timezone.now()
    m = Meeting.objects.create(title="M", start_at=start, end_at=start + timedelta(hours=1))
    bad_seg = client.post(
        reverse("crm:meeting-transcript-api", args=[m.pk]),
        data=json.dumps({"raw_text": "hello world", "segments": ["not-a-dict"]}),
        content_type="application/json",
    )
    assert bad_seg.status_code == 400
    bad_dur = client.post(
        reverse("crm:meeting-transcript-api", args=[m.pk]),
        data=json.dumps({"raw_text": "hello world", "duration_seconds": -5}),
        content_type="application/json",
    )
    assert bad_dur.status_code == 400
    assert client.get(reverse("crm:customer-create") + "?thread=not-a-uuid").status_code == 200


def test_google_cancelled_meeting_sync_is_idempotent(settings):
    settings.DEBUG = True
    account = GoogleAccount.get_solo()
    account.client_id, account.client_secret, account.refresh_token = "cid", "sec", "rt"
    account.save()
    cust = Customer.objects.create(name="Cal Client")
    start = timezone.now() + timedelta(days=1)
    m = Meeting.objects.create(title="Call", customer=cust, start_at=start, end_at=start + timedelta(hours=1), google_event_id="ev_c")
    with patch.object(google, "build") as build:
        build.return_value.events.return_value.get.return_value.execute.return_value = {"status": "cancelled"}
        assert len(google.pull_meeting(m)) == 1
        assert len(google.pull_meeting(m)) == 0
    assert cust.activities.filter(body__icontains="cancelled in Google Calendar").count() == 1


def test_pms_invalid_status_returns_400_not_nameerror(client, django_user_model):
    admin = django_user_model.objects.create_user("pms_admin", password="pw")
    set_role(admin, ADMIN)
    client.force_login(admin)
    proj = Project.objects.create(name="P1", owner=admin)
    task = Task.objects.create(project=proj, title="T1")
    res = client.post(reverse("pms:task", args=[task.pk]), {"action": "status", "status": "bogus"})
    assert res.status_code == 400
