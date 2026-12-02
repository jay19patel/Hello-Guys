import logging
import uuid
from typing import Optional, Tuple
from meta_connector.models import PlatformAccount, Contact, Message
from .whatsapp_service import WhatsAppService
from .instagram_service import InstagramService
from meta_connector.providers import get_provider

logger = logging.getLogger(__name__)


class SendError(Exception):
    """Meta could not deliver the message; the text is Meta's reason."""


def send_message(contact: Contact, text: str, sent_by=None) -> Message:
    """Send `text` to a contact on its own channel (WhatsApp / Instagram / Messenger / Telegram) and account.

        from meta_connector.services import send_message
        send_message(contact, "Hi! Your quote is ready.", sent_by=request.user)
    """
    account = contact.platform_account
    message, ok, error = MessageService.send_message(account.platform, contact.platform_user_id, text,
                                                     account_id=account.pk, sent_by=sent_by)
    if not ok:
        raise SendError(error)
    return message


class MessageService:
    """
    High-level business service orchestrating outbound messages across WhatsApp and Instagram.
    Persists records to the Message database model with direction=outgoing.
    """

    @classmethod
    def get_or_create_default_account(cls, platform: str) -> PlatformAccount:
        """
        Locates or creates a default PlatformAccount if not already in database.
        """
        account = PlatformAccount.objects.filter(platform=platform, is_active=True).first()
        if not account:
            # Credentials are filled in later from Dashboard > Settings.
            account = PlatformAccount.objects.create(
                platform=platform,
                display_name=f"Default {platform.title()} Account",
                is_active=True
            )
        return account

    @classmethod
    def send_message(
        cls,
        platform: str,
        to: str,
        text: str,
        template_name: Optional[str] = None,
        account_id: Optional[int] = None,
        sent_by=None,
    ) -> Tuple[Optional[Message], bool, str]:
        """
        Sends an outbound message to WhatsApp or Instagram, and records it in Message table.

        :param platform: 'whatsapp' or 'instagram'
        :param to: Phone number for WhatsApp, or IGSID for Instagram.
        :param text: Text content of message.
        :param template_name: Optional WhatsApp template name.
        :param account_id: Specific PlatformAccount ID to send from.
        :return: (Message instance or None when no account matched, success: bool, error_message: str)
        """
        platform = platform.lower().strip()
        if platform not in [p for p, _ in PlatformAccount.PLATFORM_CHOICES]:
            raise ValueError(f"Unsupported platform: {platform}")

        # Resolve PlatformAccount
        if account_id:
            platform_account = PlatformAccount.objects.filter(id=account_id, platform=platform, is_active=True).first()
            if not platform_account:
                return None, False, f"No active {platform} account #{account_id}."
        else:
            platform_account = cls.get_or_create_default_account(platform)

        # Resolve or create Contact
        contact, _ = Contact.objects.get_or_create(
            platform_account=platform_account,
            platform_user_id=str(to).strip(),
            defaults={
                'phone': str(to).strip() if platform == PlatformAccount.PLATFORM_WHATSAPP else '',
                'username': str(to).strip() if platform == PlatformAccount.PLATFORM_INSTAGRAM else '',
            }
        )

        # Dispatch via platform service
        if provider := get_provider(platform):
            success, response_data, error_message, external_id = provider.send_text(platform_account, to, text)
            message_id = external_id or f"{platform}_out_{uuid.uuid4().hex}"
        elif platform == PlatformAccount.PLATFORM_WHATSAPP:
            success, response_data, error_message = WhatsAppService.send_whatsapp_message(
                to_number=to,
                text=text,
                template_name=template_name,
                platform_account=platform_account
            )
            # Extract Meta wamid if available
            meta_id = None
            if success and 'messages' in response_data and len(response_data['messages']) > 0:
                meta_id = response_data['messages'][0].get('id')
            message_id = meta_id or f"wamid_out_{uuid.uuid4().hex}"

        else:  # Instagram and Messenger share the Send API (POST /me/messages with the account's token)
            success, response_data, error_message = InstagramService.send_instagram_message(
                recipient_id=to,
                text=text,
                platform_account=platform_account
            )
            meta_id = response_data.get('message_id') if success else None
            message_id = meta_id or f"mid_out_{uuid.uuid4().hex}"

        # Persist outgoing message in DB
        status = Message.STATUS_SENT if success else Message.STATUS_FAILED
        msg_type = Message.TYPE_TEMPLATE if template_name else Message.TYPE_TEXT

        # update_or_create: Meta's echo webhook for this same message can arrive (and be saved) first.
        message_obj, _ = Message.objects.update_or_create(message_id=message_id, defaults=dict(
            platform_account=platform_account,
            contact=contact,
            sent_by=sent_by if getattr(sent_by, 'is_authenticated', False) else None,
            direction=Message.DIRECTION_OUTGOING,
            message_type=msg_type,
            message_text=text,
            raw_payload=response_data,
            status=status,
            is_read=True,
        ))

        # Update contact last message time
        contact.update_last_message_time()

        return message_obj, success, error_message
