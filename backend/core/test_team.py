"""Core > Users: one place for team members and their roles."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.roles import ADMIN, AGENT, VIEWER, get_role, set_role

pytestmark = pytest.mark.django_db
User = get_user_model()


@pytest.fixture
def admin_client(client):
    boss = User.objects.create_superuser("boss", password="pw")
    client.force_login(boss)
    client.boss = boss
    return client


def post(client, **data):
    return client.post(reverse("core:users"), data, follow=True)


def test_add_member_change_role_edit_reset_and_deactivate(admin_client):
    post(admin_client, action="create-user", username="riya", first_name="Riya", password="Str0ng-pass!", role=AGENT)
    riya = User.objects.get(username="riya")
    assert get_role(riya) == AGENT and riya.is_staff and not riya.is_superuser

    post(admin_client, action="set-role", user_id=riya.pk, role=VIEWER)
    riya = User.objects.get(pk=riya.pk)  # get_role caches on the instance
    assert get_role(riya) == VIEWER and not riya.is_staff

    post(admin_client, action="edit-user", user_id=riya.pk, first_name="Riya", last_name="Shah", email="riya@x.com")
    post(admin_client, action="reset-password", user_id=riya.pk, password="An0ther-pass!")
    riya.refresh_from_db()
    assert riya.get_full_name() == "Riya Shah" and riya.email == "riya@x.com" and riya.check_password("An0ther-pass!")

    post(admin_client, action="toggle-active", user_id=riya.pk)
    assert not User.objects.get(pk=riya.pk).is_active
    assert "Riya Shah" in admin_client.get(reverse("core:users")).content.decode()


def test_weak_password_duplicate_name_and_self_change_are_refused(admin_client):
    resp = post(admin_client, action="create-user", username="x", password="12345678", role=AGENT)
    assert not User.objects.filter(username="x").exists() and "too common" in resp.content.decode()
    resp = post(admin_client, action="create-user", username="BOSS", password="Str0ng-pass!", role=AGENT)
    assert "already exists" in resp.content.decode()
    post(admin_client, action="set-role", user_id=admin_client.boss.pk, role=VIEWER)
    assert get_role(User.objects.get(pk=admin_client.boss.pk)) == ADMIN


def test_website_ai_account_cannot_be_changed(admin_client):
    bot = User.objects.create_user("website-bot")  # HELLO_GUY_AI["PUBLIC_USER"]
    post(admin_client, action="toggle-active", user_id=bot.pk)
    post(admin_client, action="set-role", user_id=bot.pk, role=ADMIN)
    bot.refresh_from_db()
    assert bot.is_active and not bot.is_superuser


def test_agent_can_work_but_not_delete_or_touch_credentials():
    user = User.objects.create_user("agent1")
    set_role(user, AGENT)
    user = User.objects.get(pk=user.pk)
    assert user.has_perms(["crm.add_customer", "crm.change_opportunity", "pms.add_task", "core.add_followup"])
    assert not user.has_perm("crm.delete_customer")
    assert not user.has_perm("meta_connector.change_metaconfig") and not user.has_perm("google_workspace.change_googleaccount")

    viewer = User.objects.create_user("viewer1")
    set_role(viewer, VIEWER)
    viewer = User.objects.get(pk=viewer.pk)
    assert viewer.has_perm("crm.view_customer") and not viewer.has_perm("crm.change_customer") and not viewer.is_staff
