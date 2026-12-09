from functools import partial
from unittest.mock import patch

import pytest
from django.core.management import call_command

from hello_guy_ai.core import engine, prompt
from hello_guy_ai.tests.conftest import FakeLLM, broker, clear_cache, fake_redis, text_stream  # noqa: F401  fixtures
from hello_guy_ai.tests.test_engine import StubRag
from meta_connector import ai_reply, tasks
from hello_guy_ai.models import Thread
from hello_guy_ai.services import chat
from meta_connector.models import Contact, Message, PlatformAccount, WebhookLog
from meta_connector.services.webhook_processor import process_webhook_payload

pytestmark = pytest.mark.django_db
SEND = 'meta_connector.services.whatsapp_service.WhatsAppService.send_whatsapp_message'


def wa_payload(mid, text, phone="919999999999"):
    return {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"phone_number_id": "PNID"},
        "contacts": [{"profile": {"name": "Ravi"}, "wa_id": phone}],
        "messages": [{"from": phone, "id": mid, "timestamp": "1", "type": "text", "text": {"body": text}}],
    }}]}]}


@pytest.fixture
def account():
    call_command("setup_website_bot")
    return PlatformAccount.objects.create(platform='whatsapp', display_name='WA', phone_number_id='PNID', ai_auto_reply=True)


def receive(payload, capture):
    with capture(execute=True):
        process_webhook_payload(WebhookLog.objects.create(platform='whatsapp', payload=payload).id)


def test_one_thread_per_contact_and_replies_sent(account, broker, monkeypatch, django_capture_on_commit_callbacks):
    llm = FakeLLM(text_stream("Hi Ravi! We build AI chatbots."), text_stream("Sure, share your email."))
    monkeypatch.setattr(engine.litellm, "completion", llm)
    monkeypatch.setattr(prompt.litellm, "completion", llm)
    monkeypatch.setattr(engine, "AgentRunner", partial(engine.AgentRunner, rag=StubRag()))

    sent = [(True, {"messages": [{"id": f"wamid.out{i}"}]}, "") for i in range(2)]
    with patch(SEND, side_effect=sent) as send:
        for mid, text in [("wamid.1", "Do you build chatbots?"), ("wamid.2", "I want a quote")]:
            receive(wa_payload(mid, text), django_capture_on_commit_callbacks)
            assert len(broker.queues[ai_reply.CHAT_QUEUE].queue) == 1  # queued for the worker
            broker.flush_all()
            ai_reply.reply_with_ai(Message.objects.get(message_id=mid).pk)  # what the worker runs

    contact = Contact.objects.get()
    thread = Thread.objects.get()  # one thread for the contact, both turns in it
    assert thread.external_id == f"whatsapp:{account.pk}:919999999999" and thread.runs.count() == 2
    assert [c.kwargs["text"] for c in send.call_args_list] == ["Hi Ravi! We build AI chatbots.", "Sure, share your email."]
    assert {m.sent_by for m in Message.objects.filter(direction='outgoing')} == {chat.public_user()}  # "AI assistant"
    history = [m["content"] for m in llm.calls[1]["messages"] if m["role"] in ("user", "assistant")]
    assert history[-3:] == ["Do you build chatbots?", "Hi Ravi! We build AI chatbots.", "I want a quote"]


def test_auto_reply_off_sends_the_chat_to_the_crm_inbox_waiting(account, broker, django_capture_on_commit_callbacks):
    PlatformAccount.objects.filter(pk=account.pk).update(ai_auto_reply=False)
    receive(wa_payload("wamid.3", "hello"), django_capture_on_commit_callbacks)
    receive(wa_payload("wamid.4", "anyone there?"), django_capture_on_commit_callbacks)
    assert not broker.queues.get(ai_reply.CHAT_QUEUE) or not broker.queues[ai_reply.CHAT_QUEUE].queue  # no AI
    thread = Thread.objects.get()
    assert thread.needs_human and thread.external_id == f"whatsapp:{account.pk}:919999999999"
    assert list(thread.messages.values_list("content", flat=True)) == ["hello", "anyone there?"]


def test_reply_from_the_meta_contact_page_takes_the_inbox_thread(account, client, django_user_model,
                                                                  django_capture_on_commit_callbacks):
    PlatformAccount.objects.filter(pk=account.pk).update(ai_auto_reply=False)
    receive(wa_payload("wamid.5", "price?"), django_capture_on_commit_callbacks)
    boss = django_user_model.objects.create_superuser("boss", password="pw")
    client.force_login(boss)
    with patch(SEND, return_value=(True, {"messages": [{"id": "wamid.out"}]}, "")):
        client.post(f"/channels/contacts/{Contact.objects.get().pk}/", {"text": "₹50k, details by email"})
    thread = Thread.objects.get()
    assert not thread.needs_human and thread.human_mode and thread.handled_by == boss
    assert list(thread.messages.values_list("content", flat=True)) == ["price?", "₹50k, details by email"]


def test_ai_switches_on_the_account_page_are_admin_only(account, client, django_user_model):
    from core.roles import AGENT, set_role

    agent = django_user_model.objects.create_user("agent1", password="pw")
    set_role(agent, AGENT)
    client.force_login(agent)
    assert client.post(f"/channels/accounts/{account.pk}/", {"action": "ai_settings"}).status_code == 403
    client.force_login(django_user_model.objects.create_superuser("boss", password="pw"))
    client.post(f"/channels/accounts/{account.pk}/", {"action": "ai_settings"})  # both switches off
    account.refresh_from_db()
    assert not account.ai_auto_reply
    client.post(f"/channels/accounts/{account.pk}/", {"action": "ai_settings", "ai_auto_reply": "on", "ai_require_approval": "on"})
    account.refresh_from_db()
    assert account.ai_auto_reply and account.ai_require_approval


def test_markdown_is_converted_for_each_platform():
    md = "## Hi\nWe are **NJ Tech Studio**. See [our work](https://nj.studio/work)."
    assert ai_reply.for_platform(md, 'whatsapp') == "Hi\nWe are *NJ Tech Studio*. See our work: https://nj.studio/work."
    assert ai_reply.for_platform(md, 'instagram') == "Hi\nWe are NJ Tech Studio. See our work: https://nj.studio/work."
    assert len(ai_reply.for_platform("x" * 5000, 'instagram')) == 1000


def test_ai_stays_quiet_for_reactions_and_while_a_human_handles_the_chat(account, django_user_model):
    bot = chat.public_user()
    contact = Contact.objects.create(platform_account=account, platform_user_id="91888")
    incoming = lambda mid, kind="text": Message.objects.create(  # noqa: E731
        platform_account=account, contact=contact, message_id=mid, message_type=kind, message_text="hi")
    assert ai_reply.skip_reason(incoming("m1"), bot) is None
    assert ai_reply.skip_reason(incoming("m2", "reaction"), bot) == "not a text message"
    agent = django_user_model.objects.create_user("agent")
    Message.objects.create(platform_account=account, contact=contact, message_id="out1", direction="outgoing",
                           message_text="Sent from the dashboard", sent_by=agent)
    assert ai_reply.skip_reason(incoming("m3"), bot) is None  # dashboard replies take the chat over instead
    Message.objects.create(platform_account=account, contact=contact, message_id="out2", direction="outgoing",
                           message_text="Sent from the phone app", raw_payload={"is_echo": True})
    assert ai_reply.skip_reason(incoming("m4"), bot) == "a team member is handling this chat"


def test_team_is_alerted_when_the_ai_cannot_answer(account, monkeypatch, django_user_model):
    from core.models import GlobalNotification as Notification
    from core.roles import AGENT, set_role

    agent = django_user_model.objects.create_user("agent")
    set_role(agent, AGENT)
    contact = Contact.objects.create(platform_account=account, platform_user_id="91777", name="Ravi")
    msg = Message.objects.create(platform_account=account, contact=contact, message_id="m9", message_text="price?")
    monkeypatch.setattr(engine.litellm, "completion", FakeLLM(RuntimeError("provider down")))
    monkeypatch.setattr(engine, "AgentRunner", partial(engine.AgentRunner, rag=StubRag()))
    with patch(SEND) as send:
        ai_reply.reply_with_ai(msg.pk)
    assert not send.called
    assert Notification.objects.get(user=agent).title == "AI could not answer Ravi"


def test_webhook_goes_to_the_durable_queue_and_is_processed_by_the_worker(client, broker, settings,  # noqa: F811
                                                                          django_capture_on_commit_callbacks):
    settings.META_WEBHOOK_ASYNC = True
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post("/api/meta/webhook/", {"object": "whatsapp_business_account", "entry": []},
                           content_type="application/json").status_code == 200
    log = WebhookLog.objects.get()
    assert not log.processed and len(broker.queues[tasks.WEBHOOK_QUEUE].queue) == 1  # queued, not in a thread
    tasks.process_webhook(log.pk)  # what the worker runs
    log.refresh_from_db()
    assert log.processed


def test_contact_page_shows_who_answers_and_takes_or_hands_back(account, client, django_user_model,
                                                                 django_capture_on_commit_callbacks):
    receive(wa_payload("wamid.9", "hi"), django_capture_on_commit_callbacks)
    contact = Contact.objects.get()
    boss = django_user_model.objects.create_superuser("boss", password="pw")
    client.force_login(boss)
    url = f"/channels/contacts/{contact.pk}/"
    assert "AI answers" in client.get(url).content.decode()

    client.post(url, {"action": "take"})
    thread = Thread.objects.get()
    assert thread.human_mode and thread.handled_by == boss
    assert "You are handling it" in client.get(url).content.decode()
    # "open this chat" links (notifications, CRM) open WhatsApp chats on this page
    assert client.get(f"/chats/{thread.pk}/").url == url
    assert client.get("/channels/chats/", {"show": "team"}).content.decode().count(f"/channels/contacts/{contact.pk}/") == 1

    client.post(url, {"action": "release"})
    thread.refresh_from_db()
    assert not thread.human_mode and not thread.needs_human


def test_one_unread_alert_per_chat_not_per_message(account, django_user_model, django_capture_on_commit_callbacks):
    from core.models import GlobalNotification
    from core.roles import AGENT, set_role

    agent = django_user_model.objects.create_user("agent1")
    set_role(agent, AGENT)
    PlatformAccount.objects.filter(pk=account.pk).update(ai_auto_reply=False)
    for i, text in enumerate(["hi", "hello?", "anyone?"]):
        receive(wa_payload(f"wamid.n{i}", text), django_capture_on_commit_callbacks)
    alerts = list(GlobalNotification.objects.filter(user=agent).values_list("title", flat=True))
    assert len(alerts) == 1 and alerts[0].startswith("Chat waiting")  # not 1 + 3 "New message"

    GlobalNotification.objects.filter(user=agent).update(is_read=True)  # read it: the next message alerts again
    receive(wa_payload("wamid.n9", "still there?"), django_capture_on_commit_callbacks)
    assert GlobalNotification.objects.filter(user=agent, is_read=False).count() == 1


def test_ai_on_answers_again_right_after_hand_back(account, client, django_user_model, django_capture_on_commit_callbacks):
    receive(wa_payload("wamid.h1", "hi"), django_capture_on_commit_callbacks)
    contact = Contact.objects.get()
    client.force_login(django_user_model.objects.create_superuser("boss", password="pw"))
    url = f"/channels/contacts/{contact.pk}/"
    with patch(SEND, return_value=(True, {"messages": [{"id": "wamid.o1"}]}, "")):
        client.post(url, {"text": "Hello from the team"})  # replying = taking over
    assert Thread.objects.get().human_mode
    msg = Message.objects.create(platform_account=account, contact=contact, message_id="wamid.h2", message_text="ok?")
    assert ai_reply.skip_reason(msg, chat.public_user()) == "handed to the team"
    client.post(url, {"action": "release"})
    assert ai_reply.skip_reason(msg, chat.public_user()) is None  # no hidden 60-minute pause
