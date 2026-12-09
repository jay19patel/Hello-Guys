# Adding a channel

A channel is a chat platform customers write to (WhatsApp, Instagram, Messenger, Telegram, …). Meta's three come in
through Meta's webhook. Every other platform is a **provider**: one module in this folder that only moves messages in
and out. Everything else is shared and works for the new channel without changes: AI auto-reply, the AI approval queue,
team hand-off, Inbox, Contacts, Message Log, Webhook Logs (with Retry), CRM customer links, Channel Settings.

## 1. Write `providers/<name>.py`

Five functions (the `ChannelProvider` protocol in `__init__.py`), plus an optional sixth. `telegram.py` is a complete,
small example to copy.

| Function | What it does |
| --- | --- |
| `authentic(account, request) -> bool` | Is this webhook call really from the platform? Check the shared secret or signature. |
| `handle_update(account, payload) -> Message \| None` | Save the `Contact` and the incoming `Message`, then send `message_received`. Return `None` for updates you ignore. |
| `send_text(account, to, text) -> (ok, raw, error, external_id)` | Send a reply. `to` is the contact's `platform_user_id`. |
| `verify(account) -> (level, message)` | The "Verify connection" button: `"ok"`, `"warn"` or `"error"` plus a sentence for people. |
| `setup(account, webhook_url) -> (ok, message)` | Register our webhook URL with the platform when the account is saved. |
| `describe(payload) -> str` *(optional)* | One readable line for the Webhook Logs page ("Riya: price please?"). |

`account.get_access_token()` gives the token the admin pasted (stored encrypted). `account.verify_token` is a random secret
made for you: send it to the platform in `setup` and compare it in `authentic`.

## 2. Register it in `CHANNELS` (`providers/__init__.py`)

```python
Channel("linkedin", "LinkedIn", "fa-brands fa-linkedin", "text-[#0A66C2]", 8000, provider=linkedin),
```

The label, icon, colour, text limit and reply window are used everywhere: sidebars, filters, logs, the reply box and
the AI reply length.

## 3. Add it to `PlatformAccount.PLATFORM_CHOICES`

Add the choice, then `python manage.py makemigrations meta_connector`. The account form then offers the new platform.

Webhooks arrive at `/api/meta/hooks/<name>/<account id>/`. `tests/test_channels.py` checks that every registered
provider implements the protocol and is in `PLATFORM_CHOICES`, so a missing piece fails the tests, not production.
