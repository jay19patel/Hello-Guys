import hashlib
import logging
import traceback
from decimal import Decimal, InvalidOperation
from django.db import IntegrityError
from django.utils import timezone
from meta_connector.models import WebhookLog, PlatformAccount, Contact, Message
from meta_connector.providers import get_provider
from meta_connector.services.profile_service import ProfileService
from meta_connector.services.auto_dm_service import AutoDMService
from meta_connector.signals import message_received

logger = logging.getLogger(__name__)


_WA_STATUS_RANK = {
    Message.STATUS_SENT: 1,
    Message.STATUS_DELIVERED: 2,
    Message.STATUS_READ: 3,
    Message.STATUS_FAILED: 3,
}
_WA_STATUS_MAP = {
    'sent': Message.STATUS_SENT,
    'delivered': Message.STATUS_DELIVERED,
    'read': Message.STATUS_READ,
    'failed': Message.STATUS_FAILED,
}


def _safe_get_or_create_contact(account: PlatformAccount, platform_user_id: str, defaults: dict):
    try:
        return Contact.objects.get_or_create(
            platform_account=account,
            platform_user_id=platform_user_id,
            defaults=defaults,
        )
    except IntegrityError:
        return Contact.objects.get(platform_account=account, platform_user_id=platform_user_id), False


def _safe_decimal(val) -> Decimal | None:
    if val in (None, ''):
        return None
    try:
        dec = Decimal(str(val))
        return dec if dec.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _received(message: Message | None) -> None:
    if message is not None:
        message_received.send(sender=Message, message=message)


def process_webhook_payload(webhook_log_id: int):
    """
    Synchronously processes incoming Meta webhook payloads without needing Celery/Redis.
    Handles message extraction, Contact upsert, deduplication, and status updates.
    """
    try:
        webhook_log = WebhookLog.objects.get(id=webhook_log_id)
    except WebhookLog.DoesNotExist:
        logger.error("WebhookLog #%s does not exist.", webhook_log_id)
        return

    payload = webhook_log.payload or {}
    meta_object = payload.get('object', '')

    try:
        if provider := get_provider(webhook_log.platform):
            account = PlatformAccount.objects.get(pk=(webhook_log.headers or {}).get('account_id'))
            provider.handle_update(account, payload)
        elif meta_object == 'whatsapp_business_account':
            _process_whatsapp_webhook(payload, webhook_log)
        elif meta_object in ['instagram', 'page']:
            _process_instagram_webhook(payload, webhook_log)
        else:
            logger.info("Unrecognized or unhandled Meta object: %s", meta_object)

        webhook_log.processed = True
        webhook_log.error_message = ''  # clear an earlier failure when a retry succeeds
        webhook_log.save(update_fields=['processed', 'error_message'])
        logger.info("Successfully processed WebhookLog #%s for object: %s", webhook_log_id, meta_object)

    except Exception as exc:
        err_trace = traceback.format_exc()
        logger.error("Error processing WebhookLog #%s: %s\n%s", webhook_log_id, exc, err_trace)
        webhook_log.error_message = f"{exc}\n{err_trace}"
        webhook_log.save(update_fields=['error_message'])


def _resolve_account(platforms: tuple, id_field: str, account_id: str) -> PlatformAccount | None:
    """The active account this event belongs to, by its Meta id.

    First-time setup: an account saved without the id adopts it from its first event. Anything else is
    skipped (logged): events are never filed under some other account, and accounts are never auto-created.
    """
    if not account_id:
        return None
    active = PlatformAccount.objects.filter(platform__in=platforms, is_active=True)
    account = active.filter(**{id_field: account_id}).first()
    if account is None:
        unclaimed = list(active.filter(**{id_field: ''})[:2])
        if len(unclaimed) == 1:  # exactly one candidate: unambiguous
            account = unclaimed[0]
            setattr(account, id_field, account_id)
            account.save(update_fields=[id_field])
    if account is None:
        logger.warning("Webhook for unknown %s %s skipped: add it in Dashboard > Settings", id_field, account_id)
    return account


def _process_whatsapp_webhook(payload: dict, webhook_log: WebhookLog):
    """
    Parses WhatsApp Cloud API webhook structure:
    payload -> entry[] -> changes[] -> value -> {metadata, contacts, messages, statuses}
    """
    entries = payload.get('entry', [])
    for entry in entries:
        changes = entry.get('changes', [])
        for change in changes:
            if change.get('field') != 'messages':
                continue

            value = change.get('value', {})
            metadata = value.get('metadata', {})
            phone_number_id = str(metadata.get('phone_number_id', '')).strip()

            account = _resolve_account((PlatformAccount.PLATFORM_WHATSAPP,), 'phone_number_id', phone_number_id)
            if account is None:
                continue

            # 1. Handle Status updates (sent, delivered, read, failed)
            statuses = value.get('statuses', [])
            for st in statuses:
                wamid = st.get('id')
                status_name = str(st.get('status') or '').lower()
                mapped_status = _WA_STATUS_MAP.get(status_name)
                if wamid and mapped_status:
                    msg_obj = Message.objects.filter(message_id=wamid).only('id', 'status', 'raw_payload').first()
                    if msg_obj and _WA_STATUS_RANK[mapped_status] >= _WA_STATUS_RANK.get(msg_obj.status, 0):
                        updates = {'status': mapped_status, 'updated_at': timezone.now()}
                        if mapped_status == Message.STATUS_FAILED and st.get('errors'):
                            payload_copy = dict(msg_obj.raw_payload or {})
                            payload_copy['status_errors'] = st.get('errors')
                            updates['raw_payload'] = payload_copy
                        Message.objects.filter(pk=msg_obj.pk).update(**updates)

            # 2. Map contacts for names
            wa_names = {}
            for wa_contact in value.get('contacts', []):
                wa_id = str(wa_contact.get('wa_id', '')).strip()
                name = wa_contact.get('profile', {}).get('name', '')
                if wa_id:
                    wa_names[wa_id] = name

            # 3. Handle Incoming Messages
            messages = value.get('messages', [])
            for msg in messages:
                message_id = msg.get('id')
                if not message_id:
                    continue

                # Deduplication check: skip if message_id already stored
                if Message.objects.filter(message_id=message_id).exists():
                    logger.info("WhatsApp duplicate message skipped: %s", message_id)
                    continue

                from_number = str(msg.get('from', '')).strip()
                if not from_number:
                    continue
                contact_name = wa_names.get(from_number, '')

                contact, _ = _safe_get_or_create_contact(
                    account,
                    from_number,
                    {'phone': from_number, 'name': contact_name},
                )
                if contact_name and not contact.name:
                    contact.name = contact_name
                contact.last_message_at = timezone.now()
                contact.save(update_fields=['name', 'last_message_at'])

                # Parse message content according to type
                msg_type = msg.get('type', Message.TYPE_UNKNOWN)
                text_content = ""
                media_id = ""
                media_mime = ""
                caption = ""
                lat = None
                lon = None

                if msg_type == 'text':
                    text_content = msg.get('text', {}).get('body', '')
                    msg_type = Message.TYPE_TEXT
                    if text_content:
                        ProfileService.extract_contact_info_from_message(contact, text_content)
                elif msg_type == 'image':
                    img_data = msg.get('image', {})
                    media_id = img_data.get('id', '')
                    media_mime = img_data.get('mime_type', '')
                    caption = img_data.get('caption', '')
                    msg_type = Message.TYPE_IMAGE
                elif msg_type == 'video':
                    vid_data = msg.get('video', {})
                    media_id = vid_data.get('id', '')
                    media_mime = vid_data.get('mime_type', '')
                    caption = vid_data.get('caption', '')
                    msg_type = Message.TYPE_VIDEO
                elif msg_type == 'audio':
                    aud_data = msg.get('audio', {})
                    media_id = aud_data.get('id', '')
                    media_mime = aud_data.get('mime_type', '')
                    msg_type = Message.TYPE_AUDIO
                elif msg_type == 'document':
                    doc_data = msg.get('document', {})
                    media_id = doc_data.get('id', '')
                    media_mime = doc_data.get('mime_type', '')
                    caption = doc_data.get('filename', '') or doc_data.get('caption', '')
                    msg_type = Message.TYPE_DOCUMENT
                elif msg_type == 'sticker':
                    stk_data = msg.get('sticker', {})
                    media_id = stk_data.get('id', '')
                    media_mime = stk_data.get('mime_type', '')
                    msg_type = Message.TYPE_STICKER
                elif msg_type == 'location':
                    loc_data = msg.get('location', {})
                    lat = _safe_decimal(loc_data.get('latitude'))
                    lon = _safe_decimal(loc_data.get('longitude'))
                    text_content = loc_data.get('name') or loc_data.get('address') or "Location Shared"
                    msg_type = Message.TYPE_LOCATION
                elif msg_type == 'reaction':
                    rx_data = msg.get('reaction', {})
                    text_content = rx_data.get('emoji', '')
                    caption = f"Reaction to {rx_data.get('message_id', '')}"
                    msg_type = Message.TYPE_REACTION
                elif msg_type == 'interactive':
                    interactive = msg.get('interactive', {})
                    text_content = (
                        interactive.get('button_reply', {}).get('title')
                        or interactive.get('list_reply', {}).get('title')
                        or "Interactive Response"
                    )
                    msg_type = Message.TYPE_TEXT
                else:
                    msg_type = Message.TYPE_UNKNOWN

                _received(Message.create_once(
                    platform_account=account,
                    contact=contact,
                    message_id=message_id,
                    direction=Message.DIRECTION_INCOMING,
                    message_type=msg_type,
                    message_text=text_content,
                    media_id=media_id,
                    media_mime_type=media_mime,
                    caption=caption,
                    latitude=lat,
                    longitude=lon,
                    raw_payload=msg,
                    status=Message.STATUS_DELIVERED
                ))
                logger.info("Saved incoming WhatsApp message: %s from %s", message_id, from_number)


IG_ATTACHMENT_TYPES = {'image': Message.TYPE_IMAGE, 'video': Message.TYPE_VIDEO, 'audio': Message.TYPE_AUDIO, 'file': Message.TYPE_DOCUMENT}


def _save_instagram_echo(account: PlatformAccount, item: dict) -> None:
    """Stores a reply sent from the Instagram app as outgoing, so the chat shows both sides."""
    msg = item.get('message') or {}
    mid = msg.get('mid')
    recipient = str((item.get('recipient') or {}).get('id', '')).strip()
    if not mid or not recipient or Message.objects.filter(message_id=mid).exists():
        return  # already saved when the dashboard / auto-DM sent it
    contact, _ = Contact.objects.get_or_create(
        platform_account=account, platform_user_id=recipient, defaults={'username': recipient})
    attachment = (msg.get('attachments') or [{}])[0]
    msg_type = Message.TYPE_TEXT if msg.get('text') or not msg.get('attachments') else IG_ATTACHMENT_TYPES.get(attachment.get('type'), Message.TYPE_UNKNOWN)
    Message.create_once(
        platform_account=account,
        contact=contact,
        message_id=mid,
        direction=Message.DIRECTION_OUTGOING,
        message_type=msg_type,
        message_text=msg.get('text', ''),
        media_url=(attachment.get('payload') or {}).get('url', ''),
        raw_payload={**msg, 'is_echo': True},
        status=Message.STATUS_SENT,
        is_read=True,
    )
    contact.update_last_message_time()
    logger.info("Saved Instagram echo (sent from the app): %s to %s", mid, recipient)


def _process_instagram_webhook(payload: dict, webhook_log: WebhookLog):
    """
    Parses Instagram Messaging API webhook structure:
    payload -> entry[] -> messaging[] -> {sender, recipient, message}
    """
    entries = payload.get('entry', [])
    for entry in entries:
        entry_id = str(entry.get('id', '')).strip()

        # Instagram and Messenger ("page") share this payload shape; the entry id is the IG account / Page id.
        platforms = (
            (PlatformAccount.PLATFORM_FACEBOOK, PlatformAccount.PLATFORM_INSTAGRAM)
            if payload.get('object') == 'page' else (PlatformAccount.PLATFORM_INSTAGRAM,)
        )
        account = _resolve_account(platforms, 'instagram_id', entry_id)
        if account is None:
            continue

        # Comments on Reels/Posts arrive as entry.changes (needs the 'comments' webhook field).
        for change in entry.get('changes', []):
            if change.get('field') == 'comments':
                AutoDMService.handle_comment(account, change.get('value', {}))

        messaging_events = entry.get('messaging', [])
        for item in messaging_events:
            sender_id = str(item.get('sender', {}).get('id', '')).strip()

            # Echo = something the business sent (Instagram app on the phone, or our own API send).
            if (item.get('message') or {}).get('is_echo') or (account.instagram_id and sender_id == account.instagram_id):
                _save_instagram_echo(account, item)
                continue

            if not sender_id:
                continue

            msg = item.get('message')
            if not msg:
                reaction = item.get('reaction')
                if reaction and reaction.get('action', 'react') != 'unreact':
                    target_mid = str(reaction.get('mid') or '')
                    rx_ts = str(item.get('timestamp') or '')
                    rx_key = hashlib.sha256(
                        f"{account.pk}:{sender_id}:{target_mid}:{reaction.get('emoji', '')}:{rx_ts}".encode("utf-8")
                    ).hexdigest()[:32]
                    rx_id = f"ig_rx_{rx_key}"
                    if not Message.objects.filter(message_id=rx_id).exists():
                        contact, _ = _safe_get_or_create_contact(account, sender_id, {'username': sender_id})
                        contact.update_last_message_time()
                        Message.create_once(
                            platform_account=account,
                            contact=contact,
                            message_id=rx_id,
                            direction=Message.DIRECTION_INCOMING,
                            message_type=Message.TYPE_REACTION,
                            message_text=reaction.get('emoji', ''),
                            raw_payload=reaction,
                            status=Message.STATUS_DELIVERED
                        )
                continue

            mid = msg.get('mid')
            if not mid:
                continue

            # Deduplication
            if Message.objects.filter(message_id=mid).exists():
                logger.info("Instagram duplicate message skipped: %s", mid)
                continue

            contact, created = _safe_get_or_create_contact(account, sender_id, {'username': sender_id})
            contact.update_last_message_time()

            # Enrich profile (name, username, profile_pic_url) from Meta Graph API
            if created or not contact.profile_pic_url or not contact.name:
                ProfileService.enrich_contact_profile(contact, account)

            text_content = msg.get('text', '')
            if text_content:
                ProfileService.extract_contact_info_from_message(contact, text_content)
            msg_type = Message.TYPE_TEXT
            media_url = ""
            media_id = ""

            attachments = msg.get('attachments', [])
            if attachments:
                first_att = attachments[0]
                att_type = first_att.get('type')
                payload_data = first_att.get('payload', {})
                media_url = payload_data.get('url', '')

                if att_type == 'image':
                    msg_type = Message.TYPE_IMAGE
                elif att_type == 'video':
                    msg_type = Message.TYPE_VIDEO
                elif att_type == 'audio':
                    msg_type = Message.TYPE_AUDIO
                elif att_type == 'file':
                    msg_type = Message.TYPE_DOCUMENT
                else:
                    msg_type = Message.TYPE_UNKNOWN

            _received(Message.create_once(
                platform_account=account,
                contact=contact,
                message_id=mid,
                direction=Message.DIRECTION_INCOMING,
                message_type=msg_type,
                message_text=text_content,
                media_url=media_url,
                media_id=media_id,
                raw_payload=msg,
                status=Message.STATUS_DELIVERED
            ))
            logger.info("Saved incoming Instagram message: %s from user: %s", mid, sender_id)
