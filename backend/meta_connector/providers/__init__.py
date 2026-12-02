"""Chat channels that are not Meta. Everything after "a message arrived" is shared: AI auto-reply, the approval
queue, team hand-off, the Inbox, CRM customer links. A provider only has to move messages in and out.

To add a channel (e.g. LinkedIn), write providers/<name>.py with these functions, add it to PROVIDERS and to
PlatformAccount.PLATFORM_CHOICES:

    authentic(account, request) -> bool                 is this webhook call really from the provider?
    handle_update(account, payload) -> Message | None   save Contact + incoming Message, fire message_received
    send_text(account, to, text) -> (ok, data, error, external_id)
    verify(account) -> (level, message)                 the "Verify connection" button: 'ok' | 'warn' | 'error'
    setup(account, webhook_url) -> (ok, message)        register our webhook with the provider (on save)

Webhooks arrive at /api/meta/hooks/<platform>/<account id>/.
"""

from types import ModuleType

from . import telegram

PROVIDERS: dict[str, ModuleType] = {"telegram": telegram}


def get_provider(platform: str) -> ModuleType | None:
    return PROVIDERS.get(platform)
