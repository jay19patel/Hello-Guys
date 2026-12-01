"""End-to-end lead → estimate → project → milestones → briefs, through the AI tools."""

import json
from datetime import timedelta

import fakeredis
import pytest
from django.utils import timezone

from core.briefs import create_meeting_prep, create_project_brief
from crm import services
from crm.models import Meeting, Opportunity, Proposal
from hello_guy_ai.core.runtime import ToolContext, registered_tools, tool_context
from pms.models import Task

pytestmark = pytest.mark.django_db


def call(user, tool_name, **args):
    with tool_context(ToolContext(user=user, agent_key="t")):
        return registered_tools()[tool_name].call(args)


def test_inquiry_needs_email_and_mobile(superuser):
    out = call(superuser, "create_inquiry", name="Ravi", email="ravi@example.com", message="Need a CRM")
    assert "mobile number" in out
    out = call(superuser, "create_inquiry", name="Ravi", phone="+919812345678", message="Need a CRM")
    assert "email address" in out
    assert not Opportunity.objects.exists()


def test_estimate_then_project_with_milestones_then_briefs(superuser):
    opp = services.create_opportunity(name="Asha", email="asha@x.com", phone="+919812345678", title="Clinic app",
                                      default_followup=False)

    out = json.loads(call(superuser, "save_estimate", reference=opp.reference, line_items=[
        {"title": "Discovery", "hours": 10, "rate": 1500}, {"title": "Build", "hours": 90, "rate": 1500}]))
    opp.refresh_from_db()
    assert out["total"] == "150,000.00" and opp.estimated_value == 150000
    assert Proposal.objects.get().status == Proposal.Status.DRAFT

    assert "Mark it Won" in call(superuser, "start_project", reference=opp.reference)
    services.set_status(opp, Opportunity.Status.WON)
    due = (timezone.localdate() + timedelta(days=30)).isoformat()
    out = json.loads(call(superuser, "start_project", reference=opp.reference, milestones=[
        {"title": "Design", "hours": 20, "due_date": due}, {"title": "Build", "hours": 80}]))
    assert out["milestones"] == ["Design", "Build"]
    assert all(t.is_group for t in Task.objects.all())
    project = opp.pms_projects.get()
    assert project.due_date.isoformat() == due
    # starting again returns the same project, no duplicate milestones
    assert json.loads(call(superuser, "start_project", reference=opp.reference))["already_existed"] is True
    assert Task.objects.count() == 2

    Task.objects.filter(title="Design").update(due_date=timezone.localdate() - timedelta(days=1))
    assert create_project_brief(project).metrics["overdue"] == 1
    mtg = Meeting.objects.create(title="Review", customer=opp.customer, opportunity=opp,
                                 start_at=timezone.now() + timedelta(minutes=30), end_at=timezone.now() + timedelta(hours=1))
    prep = create_meeting_prep(mtg)
    assert prep.metrics["overdue_tasks"] == 1
    assert any("overdue task" in s["step"] for s in prep.next_plan)


def test_scheduler_rebuilds_prep_brief_once_an_hour_before(fake_redis):
    from core.models import Brief
    from hello_guy_ai.management.commands.hello_guy_scheduler import Command

    soon = Meeting.objects.create(title="Soon", start_at=timezone.now() + timedelta(minutes=40),
                                  end_at=timezone.now() + timedelta(minutes=70))
    Meeting.objects.create(title="Later", start_at=timezone.now() + timedelta(hours=5),
                           end_at=timezone.now() + timedelta(hours=6))
    redis = fakeredis.FakeRedis()
    Command().meeting_prep(redis)
    Command().meeting_prep(redis)  # next tick: no duplicate
    rows = Brief.objects.filter(source=Brief.Source.SCHEDULED)
    assert [b.target_object_id for b in rows] == [str(soon.pk)]


def test_seed_company_flow_builds_one_linked_example_once(staff):
    from django.core.management import call_command

    call_command("seed_company_flow")
    call_command("seed_company_flow")
    opp = Opportunity.objects.get()
    assert opp.status == Opportunity.Status.WON and opp.pms_projects.get().tasks.filter(parent=None).count() == 5
    assert opp.meetings.count() == 2 and opp.payment_milestones.count() == 3


def test_project_manager_reports_issues_and_updates_tasks(superuser):
    from pms.models import Project

    today = timezone.localdate()
    project = Project.objects.create(name="Portal", owner=superuser, start_date=today - timedelta(days=20),
                                     due_date=today + timedelta(days=5))
    ms = Task.objects.create(project=project, title="Build", is_group=True, due_date=today + timedelta(days=3))
    late = Task.objects.create(project=project, parent=ms, title="Login API", assignee=superuser,
                               due_date=today - timedelta(days=2), expected_hours=4, actual_hours=6)
    Task.objects.create(project=project, parent=ms, title="Catalogue", status=Task.Status.REVIEW)

    [report] = json.loads(call(superuser, "project_health", project_id=project.pk))
    text = "\n".join(report["issues"])
    assert report["progress"] == 0 and "Behind schedule" in text and "Overdue: [" in text
    assert "Waiting for review" in text and "Over estimate" in text and "no assignee" in text
    assert report["milestones_due_7_days"] == [f"Build ({ms.due_date:%d %b})"]

    assert [t["title"] for t in json.loads(call(superuser, "list_tasks", status="overdue"))] == ["Login API"]
    assert [t["title"] for t in json.loads(call(superuser, "list_tasks", assignee="root"))] == ["Login API"]
    out = json.loads(call(superuser, "update_task", task=late.code, status="done", actual_hours=7))
    assert out["status"] == "done"
    out = json.loads(call(superuser, "create_task", project_id=project.pk, title="Payments", milestone_code=ms.code,
                          assignee="root", due_date=(today + timedelta(days=2)).isoformat(), hours=5))
    assert Task.objects.get(title="Payments").parent == ms
    [report] = json.loads(call(superuser, "project_health", project_id=project.pk))
    assert report["tasks_done"] == "1/3" and not any(i.startswith("Overdue") for i in report["issues"])
