"""Channels: the registry and provider interface, the /channels/ pages across every platform, old /meta/ links."""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from meta_connector.models import Contact, Message, PendingAIReply, PlatformAccount, WebhookLog
from meta_connector.providers import CHANNELS, PROVIDERS, ChannelProvider, channel, describe_event


def test_every_provider_implements_the_interface_and_is_a_platform_choice():
    choices = dict(PlatformAccount.PLATFORM_CHOICES)
    for key, provider in PROVIDERS.items():
        assert isinstance(provider, ChannelProvider), f"{key} is missing a ChannelProvider function"
    assert set(CHANNELS) <= set(choices), "every channel needs a PlatformAccount.PLATFORM_CHOICES entry"
    assert set(choices) <= set(CHANNELS), "every platform choice needs a Channel in providers.CHANNELS"


def test_channel_metadata_drives_limits_and_windows():
    assert channel("whatsapp").max_text == 4096 and channel("whatsapp").reply_window_hours == 24
    assert channel("telegram").max_text == 4096 and channel("telegram").reply_window_hours is None  # no 24 h rule
    assert channel("instagram").max_text == 1000
    assert channel("smoke-signal").label == "Smoke-Signal" and channel("").label == "Unknown"  # old data still renders
    assert PlatformAccount(platform="telegram").platform_icon == "fa-brands fa-telegram"


def test_events_are_described_in_one_readable_line():
    tg = {"update_id": 1, "message": {"from": {"first_name": "Riya"}, "chat": {"id": 5}, "text": "Price please?"}}
    assert describe_event("telegram", tg) == "Riya: Price please?"
    assert describe_event("telegram", {"update_id": 2, "message": {"from": {"first_name": "Riya"}, "photo": [{}]}}) == "Riya: [photo]"
    wa = {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "contacts": [{"profile": {"name": "Aman"}}], "messages": [{"from": "9198", "type": "text", "text": {"body": "Hi"}}]}}]}]}
    assert describe_event("whatsapp", wa) == "Aman: Hi"
    status = {"entry": [{"changes": [{"value": {"statuses": [{"status": "read", "recipient_id": "9198"}]}}]}]}
    assert describe_event("whatsapp", status) == "Delivery: read to 9198"
    assert describe_event("instagram", {"entry": [{"messaging": [{"message": {"text": "yo"}}]}]}) == "DM: yo"
    assert describe_event("whatsapp", {"entry": "nonsense"}) == ""  # unknown shapes fall back to the raw JSON


class ChannelsPagesTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('boss', password='pw')
        self.client.force_login(self.admin)
        wa = PlatformAccount.objects.create(platform='whatsapp', display_name='Shop WA', phone_number_id='P1')
        self.tg = PlatformAccount.objects.create(platform='telegram', display_name='Shop Bot')
        self.aman = Contact.objects.create(platform_account=wa, platform_user_id='9198', name='Aman', last_message_at=timezone.now())
        self.tina = Contact.objects.create(platform_account=self.tg, platform_user_id='55', name='Tina')
        msg = Message.objects.create(platform_account=self.tg, contact=self.tina, message_id='t1', direction='incoming', message_text='Hello bot')
        Message.objects.create(platform_account=wa, contact=self.aman, message_id='w1', direction='incoming', message_text='Hi shop')
        PendingAIReply.objects.create(platform_account=self.tg, contact=self.tina, trigger_message=msg, draft_text='Hi Tina!')
        self.tg_log = WebhookLog.objects.create(platform='telegram', headers={'account_id': self.tg.pk}, error_message='tg boom',
                                                payload={'update_id': 7, 'message': {'from': {'first_name': 'Tina'}, 'text': 'Hello bot'}})
        WebhookLog.objects.create(platform='whatsapp', payload={'object': 'whatsapp_business_account'}, processed=True)

    def test_pages_live_under_channels_and_old_meta_links_redirect(self):
        self.assertEqual(reverse('dashboard'), '/channels/')
        self.assertEqual(reverse('dashboard-approvals'), '/channels/approvals/')
        resp = self.client.get('/meta/webhooks/logs/?status=failed')
        self.assertRedirects(resp, '/channels/webhooks/logs/?status=failed', fetch_redirect_response=False)
        self.assertRedirects(self.client.get('/meta/'), '/channels/', fetch_redirect_response=False)
        self.assertEqual(reverse('meta_connector:meta-webhook'), '/api/meta/webhook/')  # Meta and Telegram still call these
        html = self.client.get(reverse('dashboard')).content.decode()
        self.assertIn('Channels', html)
        self.assertNotIn('Meta Inbox', html)

    def test_webhook_logs_cover_every_channel_with_summaries(self):
        url = reverse('dashboard-webhook-logs')
        resp = self.client.get(url)
        self.assertEqual({log.platform for log in resp.context['rows']}, {'telegram', 'whatsapp'})
        self.assertContains(resp, 'Tina: Hello bot')
        self.assertContains(resp, 'Shop Bot')  # the account a provider webhook came in for
        self.assertEqual([(key, n, failed) for key, _, n, failed in resp.context['channels']], [('whatsapp', 1, 0), ('telegram', 1, 1)])
        self.assertEqual([log.pk for log in self.client.get(url, {'q': str(self.tg_log.pk)}).context['rows']], [self.tg_log.pk])
        self.assertEqual(len(self.client.get(url, {'q': 'Hello bot'}).context['rows']), 1)  # text inside the payload
        self.assertEqual(len(self.client.get(url, {'platform': 'telegram'}).context['rows']), 1)

    def test_approvals_contacts_and_messages_filter_by_channel(self):
        approvals = self.client.get(reverse('dashboard-approvals'))
        self.assertContains(approvals, 'Hi Tina!')
        self.assertEqual(len(self.client.get(reverse('dashboard-approvals'), {'platform': 'whatsapp'}).context['approvals']), 0)
        contacts = self.client.get(reverse('dashboard-contacts'))
        self.assertEqual([c.name for c in contacts.context['rows']], ['Aman', 'Tina'])
        self.assertEqual([c.name for c in self.client.get(reverse('dashboard-contacts'), {'platform': 'telegram'}).context['rows']], ['Tina'])
        messages = self.client.get(reverse('dashboard-messages'), {'platform': 'telegram'})
        self.assertEqual([m.message_text for m in messages.context['rows']], ['Hello bot'])

    def test_telegram_has_no_reply_window_and_its_own_text_limit(self):
        resp = self.client.get(reverse('dashboard-contact', args=[self.tina.pk]))
        self.assertFalse(resp.context['window_open'] or resp.context['window_closed'])
        self.assertContains(self.client.get(reverse('dashboard-settings')), 'Available channels')
