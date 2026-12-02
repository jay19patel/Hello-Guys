from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from meta_connector.models import AutoDMLog, AutoDMRule, Contact, Message, PlatformAccount, WebhookLog
from meta_connector.roles import VIEWER, set_role


class ActivityPagesTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('boss', password='pw')
        self.acc = PlatformAccount.objects.create(platform='instagram', display_name='Brand IG', instagram_id='IG1')
        self.contact = Contact.objects.create(platform_account=self.acc, platform_user_id='9', username='riya')
        Message.objects.create(platform_account=self.acc, contact=self.contact, message_id='m1', direction='incoming', message_text='Price please?')
        Message.objects.create(platform_account=self.acc, contact=self.contact, message_id='m2', direction='outgoing', message_text='Sent you the list')
        self.rule = AutoDMRule.objects.create(platform_account=self.acc, message='Here is the link!')
        AutoDMLog.objects.create(platform_account=self.acc, contact=self.contact, media_id='P1', comment_id='c1', comment_text='link', status='sent')
        AutoDMLog.objects.create(platform_account=self.acc, contact=self.contact, media_id='P1', comment_id='c2', comment_text='hi', status='skipped', detail='No keyword')
        self.bad = WebhookLog.objects.create(platform='instagram', payload={'entry': [1]}, error_message='boom')
        self.ok = WebhookLog.objects.create(platform='whatsapp', payload={}, processed=True)

    def test_messages_filter_by_direction_and_search(self):
        self.client.force_login(self.admin)
        url = reverse('dashboard-messages')
        self.assertContains(self.client.get(url, {'direction': 'incoming'}), 'Price please?')
        self.assertNotContains(self.client.get(url, {'direction': 'incoming'}), 'Sent you the list')
        self.assertContains(self.client.get(url, {'q': 'riya'}), 'Sent you the list')

    def test_old_autodm_pages_redirect_to_the_instagram_account(self):
        self.client.force_login(self.admin)
        page = reverse('dashboard-account', args=[self.acc.pk])
        self.assertRedirects(self.client.get(reverse('dashboard-autodm-rules')), page + '#default-rule', fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('dashboard-autodm-logs')), page + '#comment-activity', fetch_redirect_response=False)

    @patch('meta_connector.services.webhook_processor.process_webhook_payload')
    def test_webhook_logs_admin_only_with_payload_and_retry(self, process):
        url = reverse('dashboard-webhook-logs')
        viewer = User.objects.create_user('v', password='pw')
        set_role(viewer, VIEWER)
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(reverse('dashboard-messages')).status_code, 200)  # viewers can read messages

        self.client.force_login(self.admin)
        resp = self.client.get(url, {'status': 'failed'})
        self.assertContains(resp, 'boom')
        self.assertContains(resp, '&quot;entry&quot;')
        self.assertNotContains(resp, f'#{self.ok.pk}<')
        self.client.post(url, {'log_id': self.bad.pk})
        process.assert_called_once_with(self.bad.pk)


class AutoDMNeedsInstagramTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('boss', password='pw')
        self.client.force_login(self.admin)
        PlatformAccount.objects.create(platform='whatsapp', display_name='WA', phone_number_id='P1')

    def test_no_global_autodm_menu_and_redirect_to_settings_without_one_instagram_account(self):
        html = self.client.get(reverse('dashboard-messages')).content.decode()
        self.assertNotIn('Auto-DM Rules', html)
        self.assertRedirects(self.client.get(reverse('dashboard-autodm-rules')), reverse('dashboard-settings'))
        for n in (1, 2):
            PlatformAccount.objects.create(platform='instagram', display_name=f'IG{n}', instagram_id=f'IG{n}')
        self.assertRedirects(self.client.get(reverse('dashboard-autodm-logs')), reverse('dashboard-settings'))


def test_failed_message_shows_metas_reason():
    m = Message(raw_payload={"error": {"message": "(#131037) x", "error_data": {"details": "Display name not approved"}}})
    assert m.failure_reason == "Display name not approved"
    assert Message(raw_payload={"status_errors": [{"title": "Re-engagement message"}]}).failure_reason == "Re-engagement message"
    assert Message(raw_payload={}).failure_reason == ""
