"""Queries over the public bot's conversations (hello_guy_ai threads)."""

from hello_guy_ai.conf import ai_settings
from hello_guy_ai.exceptions import AssistantNotFound
from hello_guy_ai.models import Message, Thread
from hello_guy_ai.services import chat


def bot_threads():
    """Every customer conversation: website visitors and WhatsApp/Instagram/Messenger DMs."""
    try:
        bot = chat.public_user()
    except AssistantNotFound:
        return Thread.objects.none()
    return Thread.objects.filter(created_by=bot, assistant_id=ai_settings.PUBLIC_AGENT).exclude(external_id="")


def website_threads():
    """Website visitor chats. WhatsApp/Instagram chats are listed in Meta → Chats."""
    return bot_threads().filter(external_id__startswith=chat.WEB_PREFIX)


def is_website(thread: Thread) -> bool:
    return thread.external_id.startswith(chat.WEB_PREFIX)


def website_ai_on() -> bool:
    from cms.models import SiteSettings

    return SiteSettings.get_solo().chat_ai_replies


def state(thread: Thread, ai_on: bool) -> str:
    """Who answers this chat now: team (taken over) | waiting | ai | off (AI replies off in the setting)."""
    if thread.human_mode:
        return "team"
    if thread.needs_human:
        return "waiting"
    return "ai" if ai_on else "off"


def transcript(thread: Thread) -> list[dict]:
    """What the visitor and the bot/team said (tool rows and empty tool-call turns left out)."""
    rows = thread.messages.filter(role__in=[Message.Role.USER, Message.Role.ASSISTANT]).exclude(content="")
    return [
        {"id": m.pk, "who": "visitor" if m.role == Message.Role.USER else
         ("staff" if m.name.startswith(chat.STAFF_NAME_PREFIX) else "ai"),
         "name": m.name.removeprefix(chat.STAFF_NAME_PREFIX), "text": m.content, "at": m.created_at}
        for m in rows.order_by("id")[:500]
    ]
