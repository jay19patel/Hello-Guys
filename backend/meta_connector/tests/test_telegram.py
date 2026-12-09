"""Telegram channel: webhook secret, incoming messages, replies, verify, and connecting from Settings."""

import json
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from meta_connector.models import Contact, Message, PlatformAccount, WebhookLog
from meta_connector.providers import telegram
from meta_connector.services import send_message
from meta_connector.services.token_service import TokenService

POST = 'meta_connector.providers.telegram.requests.post'


def tg_reply(result=None, ok=True, description=''):
    resp = MagicMock()
    resp.json.return_value = {'ok': ok, 'result': result or {}, 'description': description}
    return resp


def update(text='Hi, price?', message_id=1, chat_type='private'):
    return {'update_id': 9, 'message': {
        'message_id': message_id, 'text': text, 'chat': {'id': 555, 'type': chat_type},
        'from': {'id': 555, 'first_name': 'Riya', 'last_name': 'S', 'username': 'riya'},
    }}


class TelegramTests(TestCase):
    def setUp(self):
        self.acc = PlatformAccount.objects.create(platform='telegram', display_name='Bot', verify_token='s3cret')
        self.acc.set_access_token('123:ABC')
        self.acc.save()
        self.url = reverse('meta_connector:provider-webhook', args=['telegram', self.acc.pk])

    def post(self, payload, secret='s3cret'):
        return self.client.post(self.url, json.dumps(payload), content_type='application/json',
                                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=secret)

    def test_rejects_wrong_secret_and_unknown_accounts(self):
        self.assertEqual(self.post(update(), secret='nope').status_code, 403)
        self.assertEqual(self.client.post(reverse('meta_connector:provider-webhook', args=['telegram', 999]), '{}',
                                          content_type='application/json').status_code, 404)
        self.assertEqual(self.client.post(reverse('meta_connector:provider-webhook', args=['whatsapp', self.acc.pk]), '{}',
                                          content_type='application/json').status_code, 404)
        self.assertFalse(Message.objects.exists())

    def test_incoming_message_creates_contact_once_and_fires_signal(self):
        with patch('meta_connector.providers.telegram.message_received.send') as fired:
            self.assertEqual(self.post(update()).status_code, 200)
            self.post(update())  # Telegram re-delivery
            self.post(update(chat_type='group', message_id=2))  # groups are ignored
        contact = Contact.objects.get()
        self.assertEqual((contact.platform_user_id, contact.name, contact.username), ('555', 'Riya S', 'riya'))
        msg = Message.objects.get()
        self.assertEqual((msg.direction, msg.message_text), ('incoming', 'Hi, price?'))
        fired.assert_called_once()
        log = WebhookLog.objects.filter(platform='telegram').first()
        self.assertTrue(log.processed)
        self.assertNotIn('s3cret', json.dumps(log.headers))

    def test_send_message_goes_through_telegram(self):
        contact = Contact.objects.create(platform_account=self.acc, platform_user_id='555')
        with patch(POST, return_value=tg_reply({'message_id': 77})) as post:
            msg = send_message(contact, 'Hello!')
        self.assertEqual(post.call_args.kwargs['json'], {'chat_id': '555', 'text': 'Hello!'})
        self.assertIn('bot123:ABC/sendMessage', post.call_args.args[0])
        self.assertEqual((msg.message_id, msg.status, msg.direction), (f'tg_{self.acc.pk}_555_77', 'sent', 'outgoing'))

    def test_verify_states(self):
        with patch(POST, side_effect=[tg_reply({'username': 'acme_bot'}), tg_reply({'url': 'https://x/'})]):
            self.assertEqual(TokenService.verify(self.acc), ('ok', 'Connected as @acme_bot. Messages are arriving at this server.'))
        self.acc.refresh_from_db()
        self.assertTrue(self.acc.token_is_valid)
        with patch(POST, side_effect=[tg_reply({'username': 'acme_bot'}), tg_reply({'url': ''})]):
            self.assertEqual(TokenService.verify(self.acc)[0], 'warn')
        with patch(POST, return_value=tg_reply(ok=False, description='Unauthorized')):
            level, text = TokenService.verify(self.acc)
        self.acc.refresh_from_db()
        self.assertEqual(level, 'error')
        self.assertIn('Unauthorized', text)
        self.assertFalse(self.acc.token_is_valid)

    def test_network_error_never_leaks_the_token(self):
        import requests
        with patch(POST, side_effect=requests.ConnectionError('https://api.telegram.org/bot123:ABC/getMe')):
            level, text = TokenService.verify(self.acc)
        self.assertEqual(level, 'error')
        self.assertNotIn('123:ABC', text)

    def test_refresh_stale_skips_telegram(self):
        with patch('meta_connector.services.token_service._get') as meta_get:
            TokenService.refresh(self.acc)
        meta_get.assert_not_called()


class TelegramSettingsTests(TestCase):
    def test_connect_registers_webhook_with_a_generated_secret(self):
        self.client.force_login(User.objects.create_superuser('boss', password='pw'))
        with patch.object(telegram, 'setup', return_value=(True, '')) as setup, \
                patch.object(telegram, 'verify', return_value=('ok', 'Connected as @acme_bot.')):
            resp = self.client.post(reverse('dashboard-account-new'), {
                'platform': 'telegram', 'display_name': 'Support bot', 'raw_access_token': '123:ABC',
                'is_active': 'on', 'ai_auto_reply': 'on'}, follow=True)
        acc = PlatformAccount.objects.get(platform='telegram')
        self.assertEqual(acc.get_access_token(), '123:ABC')
        self.assertGreater(len(acc.verify_token), 20)
        hook = setup.call_args.args[1]
        self.assertTrue(hook.endswith(f'/api/meta/hooks/telegram/{acc.pk}/'))
        self.assertContains(resp, 'Connected as @acme_bot.')

    def test_dashboard_on_http_registers_the_ngrok_https_hook(self):
        self.client.force_login(User.objects.create_superuser('boss', password='pw'))
        with self.settings(NGROK_DOMAIN='acme.ngrok-free.dev'), \
                patch.object(telegram, 'setup', return_value=(True, '')) as setup, \
                patch.object(telegram, 'verify', return_value=('ok', 'Connected.')):
            self.client.post(reverse('dashboard-account-new'), {
                'platform': 'telegram', 'display_name': 'Bot', 'raw_access_token': '123:ABC', 'is_active': 'on'})
        acc = PlatformAccount.objects.get(platform='telegram')
        self.assertEqual(setup.call_args.args[1], f'https://acme.ngrok-free.dev/api/meta/hooks/telegram/{acc.pk}/')
