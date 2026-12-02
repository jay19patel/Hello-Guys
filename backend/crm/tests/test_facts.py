"""Customer memory: rule facts appear, update, resolve; manual facts; meeting prep and AI tools use them."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core import follow_ups
from core.models import FollowUp
from crm import facts
from crm.models import Customer, CustomerFact, EmailMessage, Opportunity
from meta_connector.roles import AGENT, set_role
from pms.models import Milestone, Project, Task

pytestmark = pytest.mark.django_db


@pytest.fixture
def agent(django_user_model):
    user = django_user_model.objects.create_user("agent", "a@test.com", "pw", is_staff=True)
    set_role(user, AGENT)
    return user


@pytest.fixture
def customer(agent):
    return Customer.objects.create(name="Acme", email="acme@test.com", owner=agent)


def _done_followup(customer, when):
    fu = follow_ups.schedule_follow_up(title="Ping", due_at=when, customer=customer, notify_now=False)
    FollowUp.objects.filter(pk=fu.pk).update(status=FollowUp.Status.DONE, completed_at=when)


def test_no_reply_after_follow_ups_and_resolves_when_they_write(customer):
    now = timezone.now()
    EmailMessage.objects.create(customer=customer, direction="incoming", sender="acme@test.com", recipient="us@test.com",
                                subject="Hi", body="x", sent_at=now - timedelta(days=10))
    _done_followup(customer, now - timedelta(days=5))
    facts.refresh_facts(customer)
    assert not customer.facts.filter(key="no_reply").exists()  # one silent follow-up is normal

    _done_followup(customer, now - timedelta(days=2))
    facts.refresh_facts(customer)
    fact = customer.facts.get(key="no_reply")
    assert fact.text.startswith("2 follow-ups done with no reply") and fact.resolved_at is None

    EmailMessage.objects.create(customer=customer, direction="incoming", sender="acme@test.com", recipient="us@test.com",
                                subject="Back", body="y", sent_at=now)
    facts.refresh_facts(customer)
    fact.refresh_from_db()
    assert fact.resolved_at is not None


def test_project_delay_fact_updates_instead_of_duplicating(customer, agent):
    today = timezone.localdate()
    project = Project.objects.create(name="Website", owner=agent, customer=customer)
    Task.objects.create(project=project, title="Header", due_date=today - timedelta(days=3))
    assert facts.refresh_facts(customer) >= 1
    assert agent.global_notifications.filter(title__contains="Delay").exists()  # owner told about high-importance facts

    Milestone.objects.create(project=project, title="Design approved", due_date=today - timedelta(days=1))
    facts.refresh_facts(customer)
    delay = customer.facts.get(key=f"delay:project:{project.pk}")
    assert "Design approved" in delay.text and "1 task late" in delay.text
    assert customer.facts.filter(key__startswith="delay:").count() == 1


def test_pipeline_stale_deal_payment_and_mood(customer):
    opp = Opportunity.objects.create(customer=customer, title="App", estimated_value=50000)
    Opportunity.objects.filter(pk=opp.pk).update(updated_at=timezone.now() - timedelta(days=20))
    opp.payment_milestones.create(title="Advance", amount=10000, due_date=timezone.localdate() - timedelta(days=1))
    EmailMessage.objects.create(customer=customer, direction="incoming", sentiment="angry", sender="acme@test.com",
                                recipient="us@test.com", subject="Still waiting", body="!!")
    facts.refresh_facts(customer)
    keys = set(customer.facts.values_list("key", flat=True))
    assert {"pipeline", f"stale:opp:{opp.pk}", "mood"} <= keys
    assert any(k.startswith("payment:") for k in keys)
    assert "50,000" in customer.facts.get(key="pipeline").text


def test_customer_page_shows_and_manages_points(client, customer, agent):
    client.force_login(agent)
    url = reverse("crm:customer", args=[customer.pk])
    client.post(url, {"action": "fact_add", "text": "Prefers WhatsApp", "kind": "preference", "importance": "3"})
    fact = customer.facts.get()
    assert fact.created_by == agent and fact.importance == 3
    assert "Prefers WhatsApp" in client.get(url).content.decode()
    client.post(url, {"action": "fact_resolve", "fact_id": fact.pk})
    fact.refresh_from_db()
    assert fact.resolved_at is not None
    client.post(url, {"action": "fact_delete", "fact_id": fact.pk})
    assert not customer.facts.exists()


def test_meeting_prep_includes_talking_points(customer, agent):
    from core.briefs import create_meeting_prep
    from crm.models import Meeting

    facts.add_fact(customer, "Promised the design by Friday", kind="promise", importance=3)
    start = timezone.now() + timedelta(hours=2)
    meeting = Meeting.objects.create(title="Review", customer=customer, start_at=start, end_at=start + timedelta(hours=1))
    brief = create_meeting_prep(meeting)
    assert any("Promised the design by Friday" in p for p in brief.key_points)
    assert any("Raise: Promised the design" in s["step"] for s in brief.next_plan)


def test_daily_job_runs_for_busy_customers(customer, agent):
    from core.jobs import run_customer_memory

    project = Project.objects.create(name="Site", owner=agent, customer=customer)
    Task.objects.create(project=project, title="Late", due_date=timezone.localdate() - timedelta(days=1))
    summary = run_customer_memory()
    assert "1 project owner(s) alerted" in summary
    assert CustomerFact.objects.filter(customer=customer, kind="delay").exists()


def test_note_proposal_and_payment_delete_rules(client, customer, agent, django_user_model):
    from crm.models import Activity, Proposal
    from meta_connector.roles import ADMIN

    opp = Opportunity.objects.create(customer=customer, title="App")
    mine = Activity.objects.create(customer=customer, kind="note", body="mine", created_by=agent)
    other = django_user_model.objects.create_user("other", "o@test.com", "pw", is_staff=True)
    set_role(other, AGENT)
    theirs = Activity.objects.create(customer=customer, kind="note", body="theirs", created_by=other)
    system = Activity.objects.create(customer=customer, kind="system", body="auto")
    client.force_login(agent)
    url = reverse("crm:customer", args=[customer.pk])
    client.post(url, {"action": "note-delete", "activity_id": mine.pk})
    assert client.post(url, {"action": "note-delete", "activity_id": theirs.pk}).status_code == 403
    assert client.post(url, {"action": "note-delete", "activity_id": system.pk}).status_code == 404
    assert set(Activity.objects.values_list("body", flat=True)) == {"theirs", "auto"}

    prop = Proposal.objects.create(opportunity=opp, title="v1", amount=100)
    pay = opp.payment_milestones.create(title="Advance", amount=10)
    ourl = reverse("crm:opportunity", args=[opp.pk])
    assert client.post(ourl, {"action": "proposal-delete", "proposal_id": prop.pk}).status_code == 403  # agents cannot
    admin = django_user_model.objects.create_user("boss", "b@test.com", "pw", is_staff=True)
    set_role(admin, ADMIN)
    client.force_login(admin)
    client.post(ourl, {"action": "proposal-delete", "proposal_id": prop.pk})
    client.post(ourl, {"action": "milestone-delete", "milestone_id": pay.pk})
    assert not opp.proposals.exists() and not opp.payment_milestones.exists()
