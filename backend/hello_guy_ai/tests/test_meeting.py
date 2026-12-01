"""Tests for AI Meeting Room specialist discovery, optimal routing, and endpoints."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from hello_guy_ai.services import meeting


@pytest.mark.django_db
def test_list_meeting_agents_excludes_monolithic_and_public(django_user_model) -> None:
    staff = django_user_model.objects.create_user(username="mtg_staff", password="secret", is_staff=True)
    agents = meeting.list_meeting_agents(staff)
    ids = {a["id"] for a in agents}
    assert "website_assistant" not in ids
    assert "hello_guy" not in ids
    assert "sales_assistant" in ids
    assert "site_analyst" in ids
    assert "ops_analyst" in ids
    assert "general_assistant" in ids


@pytest.mark.django_db
def test_keyword_router_picks_optimal_specialist(django_user_model) -> None:
    staff = django_user_model.objects.create_user(username="mtg_router", password="secret", is_staff=True)
    with patch.object(meeting, "_llm_route", return_value=None):
        targets_general, _ = meeting.route_query(staff, "How are you? What is the date and time?")
        assert [t["id"] for t in targets_general] == ["general_assistant"]

        targets_sales, _ = meeting.route_query(staff, "Aaj ke kitne leads aur opportunities hain?")
        assert [t["id"] for t in targets_sales] == ["sales_assistant"]

        targets_customers, _ = meeting.route_query(staff, "Give me list of all customers.")
        assert [t["id"] for t in targets_customers] == ["sales_assistant"]

        targets_followup, _ = meeting.route_query(staff, "yes send", last_agent_id="sales_assistant")
        assert [t["id"] for t in targets_followup] == ["sales_assistant"]

        targets_email, _ = meeting.route_query(staff, "please send email to Hiten")
        assert [t["id"] for t in targets_email] == ["sales_assistant"]

        targets_site, _ = meeting.route_query(staff, "Top blog posts aur website traffic dikhao")
        assert [t["id"] for t in targets_site] == ["site_analyst"]

        targets_ops, _ = meeting.route_query(staff, "Pending reminders aur tasks ka status batao")
        assert [t["id"] for t in targets_ops] == ["project_planner", "ops_analyst"]

        targets_pm, _ = meeting.route_query(staff, "Patel Pharma project me kya issue hai? overdue kya hai?")
        assert [t["id"] for t in targets_pm] == ["project_planner"]

        targets_all, _ = meeting.route_query(staff, "Give me today's full briefing")
        assert len(targets_all) >= 2


@pytest.mark.django_db
def test_meeting_page_and_api_endpoints(client, django_user_model) -> None:
    staff = django_user_model.objects.create_user(username="mtg_api", password="secret", is_staff=True)
    client.force_login(staff)

    page_resp = client.get("/ai/meeting/")
    assert page_resp.status_code == 200
    assert b"Meeting with AI" in page_resp.content

    agents_resp = client.get("/api/ai/meeting/agents")
    assert agents_resp.status_code == 200
    assert any(a["id"] == "ops_analyst" for a in agents_resp.json())

    from hello_guy_ai.services.agents import resolve_agent

    assert resolve_agent("ops_analyst", staff).tools

    fake_run = MagicMock(pk="11111111-1111-1111-1111-111111111111")
    fake_msg = MagicMock(pk=42)
    with (
        patch.object(meeting, "_llm_route", return_value=None),
        patch("hello_guy_ai.services.meeting.chat.post_message", return_value=(fake_msg, fake_run)),
        patch("hello_guy_ai.services.meeting.chat.stream_url", return_value="/api/ai/runs/11111111-1111-1111-1111-111111111111/stream"),
    ):
        ask_resp = client.post(
            "/api/ai/meeting/ask",
            data='{"message": "Aaj ke kitne leads hain?", "mode": "auto"}',
            content_type="application/json",
        )
    assert ask_resp.status_code == 200
    body = ask_resp.json()
    assert len(body["dispatches"]) == 1
    assert body["dispatches"][0]["agent_id"] == "sales_assistant"
    assert body["dispatches"][0]["voice"] == "en-GB-RyanNeural"

    tok_resp = client.post("/api/ai/meeting/token")
    assert tok_resp.status_code == 200
    tok = tok_resp.json()
    assert tok["token"]
    assert tok["room"].startswith("meeting-")
