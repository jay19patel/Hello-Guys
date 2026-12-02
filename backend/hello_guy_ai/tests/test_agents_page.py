"""The Agents page: employee cards, run stats, and one-click suggested jobs."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from hello_guy_ai.models import Run, Thread, Trigger


class AgentsPageTests(TestCase):
    def setUp(self) -> None:
        self.admin = get_user_model().objects.create_superuser("boss", password="pw")
        self.staff = get_user_model().objects.create_user("staff", password="pw", is_staff=True)

    def test_lists_agents_with_runs_and_suggested_jobs(self) -> None:
        thread = Thread.objects.create(assistant_id="sales_assistant", created_by=self.admin)
        Run.objects.create(thread=thread, status=Run.Status.SUCCEEDED)
        Run.objects.create(thread=thread, status=Run.Status.FAILED)
        self.client.force_login(self.admin)
        res = self.client.get(reverse("hello_guy_ai_agents"))
        self.assertEqual(res.status_code, 200)
        sales = next(a for a in res.context["agents"] if a["id"] == "sales_assistant")
        self.assertEqual((sales["stats"]["total"], sales["stats"]["failed"]), (2, 1))
        self.assertEqual([j["key"] for j in sales["suggested"]], ["followup_sweep"])
        self.assertEqual(res.context["runs_chart"]["datasets"][1]["data"][-1], 1)

    def test_give_job_creates_scheduled_trigger_once(self) -> None:
        self.client.force_login(self.admin)
        url = reverse("hello_guy_ai_agents")
        self.client.post(url, {"job": "followup_sweep"})
        self.client.post(url, {"job": "followup_sweep"})
        trig = Trigger.objects.get()
        self.assertEqual((trig.agent_id, trig.event, trig.cron), ("sales_assistant", "scheduled", "0 10 * * 1-5"))
        trig.full_clean()  # the stored template and cron are valid
        sales = next(a for a in self.client.get(url).context["agents"] if a["id"] == "sales_assistant")
        self.assertEqual(sales["suggested"], [])

    def test_only_admin_can_add_jobs(self) -> None:
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("hello_guy_ai_agents")).status_code, 200)
        self.assertEqual(self.client.post(reverse("hello_guy_ai_agents"), {"job": "project_watch"}).status_code, 403)
        self.assertFalse(Trigger.objects.exists())


class TriggerEditTests(TestCase):
    def test_admin_edits_a_trigger_in_place(self) -> None:
        admin = get_user_model().objects.create_superuser("boss", password="pw")
        trig = Trigger.objects.create(name="Sweep", agent_id="sales_assistant", event="scheduled", cron="0 10 * * 1-5",
                                      prompt_template="old", run_as=admin)
        self.client.force_login(admin)
        url = reverse("hello_guy_ai_triggers")
        self.assertContains(self.client.get(url, {"edit": trig.pk}), "Save changes")
        self.client.post(url, {"action": "update", "id": trig.pk, "name": "Sweep v2", "agent_id": "sales_assistant",
                               "event": "scheduled", "cron": "0 11 * * 1-5", "prompt_template": "new", "run_as": admin.pk})
        trig.refresh_from_db()
        self.assertEqual((trig.name, trig.cron, trig.prompt_template, trig.enabled), ("Sweep v2", "0 11 * * 1-5", "new", False))
        self.assertEqual(Trigger.objects.count(), 1)
