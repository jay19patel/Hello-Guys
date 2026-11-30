"""Tests for pagination and filtering across Hello Guy AI console views."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from hello_guy_ai.models import AgentMemory, Document, KnowledgeBase, Message, Run, Thread, Trigger


class ConsolePaginationTests(TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user(
            username="staff_admin", password="pw", is_staff=True
        )
        self.client.force_login(self.user)

    def test_ai_threads_pagination_and_state_filter(self) -> None:
        for i in range(30):
            Thread.objects.create(
                name=f"Thread {i:02d}",
                assistant_id="website_assistant",
                created_by=self.user,
                needs_human=(i == 0),
                human_mode=(i == 1),
            )

        res1 = self.client.get(reverse("hello_guy_ai_threads"))
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(len(res1.context["threads"]), 25)
        self.assertEqual(res1.context["page_obj"].paginator.count, 30)
        self.assertIn("page=2", res1.content.decode())

        res2 = self.client.get(reverse("hello_guy_ai_threads") + "?page=2")
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(len(res2.context["threads"]), 5)

        res_wait = self.client.get(reverse("hello_guy_ai_threads") + "?state=waiting")
        self.assertEqual(res_wait.status_code, 200)
        self.assertEqual(res_wait.context["page_obj"].paginator.count, 1)

    def test_ai_thread_detail_paginates_messages_and_runs(self) -> None:
        thread = Thread.objects.create(
            name="Long Thread", assistant_id="website_assistant", created_by=self.user
        )
        for i in range(55):
            Message.objects.create(thread=thread, role=Message.Role.USER, content=f"Msg {i}")
        for i in range(30):
            Run.objects.create(
                thread=thread, status=Run.Status.SUCCEEDED, prompt_tokens=10, completion_tokens=5
            )

        res = self.client.get(reverse("hello_guy_ai_thread_detail", args=[thread.pk]))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.context["msgs"]), 50)
        self.assertEqual(len(res.context["runs"]), 25)
        self.assertIn("runs_page=2", res.content.decode())

    def test_ai_memory_pagination_and_search(self) -> None:
        for i in range(28):
            AgentMemory.objects.create(
                agent_key="website_assistant",
                scope=AgentMemory.Scope.AGENT,
                content=f"Fact {i}" + (" special_kw" if i == 0 else ""),
            )

        res = self.client.get(reverse("hello_guy_ai_memory"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.context["memories"]), 25)
        self.assertEqual(res.context["page_obj"].paginator.count, 28)

        res_q = self.client.get(reverse("hello_guy_ai_memory") + "?q=special_kw")
        self.assertEqual(res_q.status_code, 200)
        self.assertEqual(res_q.context["page_obj"].paginator.count, 1)

    def test_ai_knowledge_documents_pagination(self) -> None:
        kb = KnowledgeBase.objects.create(slug="docs", name="Docs")
        for i in range(27):
            Document.objects.create(knowledge_base=kb, title=f"Doc {i}", uploaded_by=self.user)

        res = self.client.get(reverse("hello_guy_ai_knowledge"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.context["documents"]), 25)
        self.assertEqual(res.context["page_obj"].paginator.count, 27)

    def test_ai_triggers_pagination(self) -> None:
        for i in range(27):
            Trigger.objects.create(
                name=f"Trigger {i}",
                agent_id="website_assistant",
                event=Trigger.Event.SCHEDULED,
                cron="0 9 * * *",
                prompt_template="Hello",
                run_as=self.user,
            )

        res = self.client.get(reverse("hello_guy_ai_triggers"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.context["triggers"]), 25)
        self.assertEqual(res.context["page_obj"].paginator.count, 27)
