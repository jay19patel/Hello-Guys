from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from cms.models import Project
from core.models import FollowUp, FollowUpChannel, GlobalNotification
from crm.models import Customer, Opportunity
from meta_connector.models import PlatformAccount
from core.roles import AGENT, VIEWER, set_role

pytestmark = pytest.mark.django_db


def test_hub_needs_a_dashboard_role(client, django_user_model):
    assert '/channels/login/' in client.get(reverse('core:portal')).url
    client.force_login(django_user_model.objects.create_user('nobody', password='Password123!'))
    assert client.get(reverse('core:portal')).status_code == 403


def test_hub_shows_each_module(client, django_user_model):
    user = django_user_model.objects.create_user('viewer', password='Password123!', first_name='Jay', last_name='Patel')
    set_role(user, VIEWER)
    client.force_login(user)
    PlatformAccount.objects.create(platform='whatsapp', display_name='WA', phone_number_id='wa_1', is_active=True)
    Opportunity.objects.create(customer=Customer.objects.create(name='John'), title='Website')
    Project.objects.create(title='Portal', slug='portal', description='Web portal', is_active=True, featured=True)
    FollowUp.objects.create(title='Overdue callback', due_at=timezone.now() - timedelta(hours=2))
    response = client.get(reverse('core:portal'))
    assert response.status_code == 200
    content = response.content.decode()
    for text in (
        'Jay Patel',
        'Viewer',
        'Core',
        'CRM',
        'CMS Studio',
        'Projects',
        'Channels',
        'Creative Studio',
        '/creative-studio/',
        'Hello Guy AI',
        'Google Workspace',
        '/core/',
        '/crm/',
        '/cms/',
        '/pms/',
        '/channels/',
        '/ai/analytics/',
        '/google/',
        'Needs Attention Today',
        '1 overdue follow-up',
    ):
        assert text in content


def test_core_pages_overview_notifications_and_channels(client, django_user_model):
    agent = django_user_model.objects.create_user('agent', password='Password123!')
    set_role(agent, AGENT)
    client.force_login(agent)

    GlobalNotification.objects.create(user=agent, title='Deal updated', category='crm')
    assert client.get(reverse('core:overview')).status_code == 200
    notif_res = client.get(reverse('core:notifications-page'))
    assert notif_res.status_code == 200 and 'Deal updated' in notif_res.content.decode()

    ch_res = client.post(reverse('core:channels'), {'action': 'create', 'name': 'Telegram', 'icon': 'fa-brands fa-telegram'})
    assert ch_res.status_code == 302
    assert FollowUpChannel.objects.filter(name='Telegram').exists()
    assert 'Telegram' in client.get(reverse('core:channels')).content.decode()
