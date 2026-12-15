"""Integration tests for Phase 6: multi-agent AI runtime, 2 specialist agents, Google/CRM tools."""

import json

import httpx
import respx


async def _setup_admin_and_google(client: httpx.AsyncClient) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/register",
        json={"username": "aiadmin", "password": "StrongPassword!123"},
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"username": "aiadmin", "password": "StrongPassword!123"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    await client.patch("/api/v1/ai/console/settings", headers=headers, json={"ai_enabled": True})

    await client.put(
        "/api/v1/google/config",
        headers=headers,
        json={
            "client_id": "test-google-client-id",
            "client_secret": "test-google-secret",
            "refresh_token": "test-refresh-token",
            "email": "ops@helloguys.ai",
        },
    )
    await client.post(
        "/api/v1/ai/console/models",
        headers=headers,
        json={
            "name": "gpt-4o-mini",
            "kind": "chat",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-test-secret-key",
            "is_default": True,
        },
    )
    return headers


@respx.mock
async def test_two_agents_collaborate_create_customer_sheet_and_meet(
    client: httpx.AsyncClient,
) -> None:
    headers = await _setup_admin_and_google(client)

    # 1. Verify the 2 default specialist agents are ready out of the box.
    agents_resp = await client.get("/api/v1/ai/agents", headers=headers)
    assert agents_resp.status_code == 200
    agent_ids = {a["agent_id"] for a in agents_resp.json()}
    assert {"sales_assistant", "workspace_assistant"}.issubset(agent_ids)

    # 2. Mock Google Workspace upstream endpoints (Token + Sheet + Calendar/Meet).
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "ya29.ai-token", "expires_in": 3600})
    )
    respx.post("https://sheets.googleapis.com/v4/spreadsheets").mock(
        return_value=httpx.Response(
            200,
            json={
                "spreadsheetId": "sheet_ai_777",
                "spreadsheetUrl": "https://docs.google.com/spreadsheets/d/sheet_ai_777",
            },
        )
    )
    respx.post(
        "https://sheets.googleapis.com/v4/spreadsheets/sheet_ai_777/values/Sheet1!A1:append"
    ).mock(return_value=httpx.Response(200, json={"updates": {"updatedRows": 1}}))
    respx.post("https://www.googleapis.com/calendar/v3/calendars/primary/events").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "gcal_ai_777",
                "htmlLink": "https://calendar.google.com/event?eid=ai777",
                "hangoutLink": "https://meet.google.com/xyz-uvwx-rst",
            },
        )
    )

    # 3. Mock OpenAI Chat Completions multi-turn sequence:
    #    Turn 1 (sales_assistant): calls create_customer
    #    Turn 2 (sales_assistant): calls delegate_to_agent -> workspace_assistant
    #      Turn 3 (workspace_assistant): calls create_google_sheet + schedule_google_meeting
    #      Turn 4 (workspace_assistant): returns URLs to sales_assistant
    #    Turn 5 (sales_assistant): final answer to user
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "create_customer",
                                            "arguments": json.dumps(
                                                {
                                                    "name": "Aarav Mehta",
                                                    "email": "aarav@mehtatech.in",
                                                    "phone": "+919988776655",
                                                    "company": "Mehta Tech",
                                                }
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 25},
                },
            ),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_2",
                                        "type": "function",
                                        "function": {
                                            "name": "delegate_to_agent",
                                            "arguments": json.dumps(
                                                {
                                                    "agent_id": "workspace_assistant",
                                                    "instruction": (
                                                        "Create sheet 'Aarav Onboarding' and "
                                                        "schedule Google Meet for customer_id=1 "
                                                        "on 2026-12-15T15:00:00+05:30."
                                                    ),
                                                }
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 140, "completion_tokens": 30},
                },
            ),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_3",
                                        "type": "function",
                                        "function": {
                                            "name": "create_google_sheet",
                                            "arguments": json.dumps(
                                                {
                                                    "title": "Aarav Onboarding",
                                                    "headers": ["Task", "Status"],
                                                    "customer_id": 1,
                                                }
                                            ),
                                        },
                                    },
                                    {
                                        "id": "call_4",
                                        "type": "function",
                                        "function": {
                                            "name": "schedule_google_meeting",
                                            "arguments": json.dumps(
                                                {
                                                    "title": "Aarav Kickoff Meet",
                                                    "start_at_iso": "2026-12-15T15:00:00+05:30",
                                                    "duration_minutes": 30,
                                                    "attendees": ["aarav@mehtatech.in"],
                                                    "customer_id": 1,
                                                    "with_google_meet": True,
                                                }
                                            ),
                                        },
                                    },
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 45},
                },
            ),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": (
                                    "Created Sheet sheet_ai_777 "
                                    "and Meet https://meet.google.com/xyz-uvwx-rst."
                                ),
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 160, "completion_tokens": 20},
                },
            ),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": (
                                    "Done! Customer Aarav Mehta saved in CRM, Sheet created "
                                    "(sheet_ai_777), and Google Meet scheduled "
                                    "(https://meet.google.com/xyz-uvwx-rst)."
                                ),
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 180, "completion_tokens": 30},
                },
            ),
        ]
    )

    # 4. Create thread with sales_assistant and send prompt.
    thread = await client.post(
        "/api/v1/ai/threads",
        headers=headers,
        json={"agent_id": "sales_assistant", "title": "Onboard Aarav Mehta"},
    )
    assert thread.status_code == 201
    thread_id = thread.json()["id"]

    msg_resp = await client.post(
        f"/api/v1/ai/threads/{thread_id}/messages",
        headers=headers,
        json={"content": "Create customer Aarav Mehta and set up a Google Sheet + Google Meet."},
    )
    assert msg_resp.status_code == 200
    body = msg_resp.json()
    assert body["run"]["status"] == "succeeded"
    assert "https://meet.google.com/xyz-uvwx-rst" in body["reply"]["content"]

    # 5. Verify side effects in real SQLite CRM & GoogleFile tables.
    custs = await client.get("/api/v1/crm/customers", headers=headers)
    assert custs.json()["total"] == 1
    assert custs.json()["items"][0]["email"] == "aarav@mehtatech.in"

    meets = await client.get("/api/v1/crm/meetings", headers=headers)
    assert meets.json()["total"] == 1
    assert meets.json()["items"][0]["meet_url"] == "https://meet.google.com/xyz-uvwx-rst"

    gfiles = await client.get("/api/v1/google/files", headers=headers)
    assert len(gfiles.json()) == 1
    assert gfiles.json()[0]["kind"] == "spreadsheet"


async def test_ai_knowledge_triggers_and_safe_expr(client: httpx.AsyncClient) -> None:
    headers = await _setup_admin_and_google(client)

    kb = await client.post(
        "/api/v1/ai/console/knowledge",
        headers=headers,
        json={"slug": "agency-playbook", "name": "Agency Playbook"},
    )
    assert kb.status_code == 201

    doc = await client.post(
        "/api/v1/ai/console/knowledge/agency-playbook/documents",
        headers=headers,
        json={
            "title": "Onboarding Checklist",
            "content": (
                "Always create CRM customer first, then share Google Meet link and tracker Sheet."
            ),
        },
    )
    assert doc.status_code == 201

    # Valid safe AST trigger succeeds.
    trig = await client.post(
        "/api/v1/ai/console/triggers",
        headers=headers,
        json={
            "name": "High Value Lead Alert",
            "agent_id": "sales_assistant",
            "event_type": "opportunity.created",
            "condition_expr": "estimated_value >= 100000 and status == 'new'",
            "prompt_template": "Prepare brief for {title}",
            "cron_expr": "*/15 * * * *",
        },
    )
    assert trig.status_code == 201

    # Unsafe Python code injection in condition_expr must be rejected with 422.
    bad_trig = await client.post(
        "/api/v1/ai/console/triggers",
        headers=headers,
        json={
            "name": "Bad Trigger",
            "agent_id": "sales_assistant",
            "condition_expr": "__import__('os').system('ls')",
            "prompt_template": "nope",
        },
    )
    assert bad_trig.status_code == 422


@respx.mock
async def test_general_assistant_replies_directly_and_routes_crm(
    client: httpx.AsyncClient,
) -> None:
    headers = await _setup_admin_and_google(client)

    agents_resp = await client.get("/api/v1/ai/agents", headers=headers)
    assert agents_resp.status_code == 200
    assert agents_resp.json()[0]["agent_id"] == "general_assistant"

    # Default thread uses general_assistant.
    thread_resp = await client.post("/api/v1/ai/threads", headers=headers, json={})
    assert thread_resp.status_code == 201
    thread_id = thread_resp.json()["id"]
    assert thread_resp.json()["agent_id"] == "general_assistant"

    respx.post("https://api.openai.com/v1/chat/completions").mock(
        side_effect=[
            # 1) Direct general greeting reply
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "Hello! How can I help you today?",
                            }
                        }
                    ]
                },
            ),
            # 2) general_assistant delegates CRM prompt -> sales_assistant
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_route_crm",
                                        "type": "function",
                                        "function": {
                                            "name": "delegate_to_agent",
                                            "arguments": json.dumps(
                                                {
                                                    "agent_id": "sales_assistant",
                                                    "instruction": (
                                                        "Create CRM customer Priya Verma"
                                                    ),
                                                }
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            ),
            # 3) sales_assistant calls create_customer
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_crm_cust",
                                        "type": "function",
                                        "function": {
                                            "name": "create_customer",
                                            "arguments": json.dumps(
                                                {"name": "Priya Verma", "email": "priya@demo.in"}
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            ),
            # 4) crm_assistant summarizes back to general_assistant
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "Created customer Priya Verma.",
                            }
                        }
                    ]
                },
            ),
            # 5) general_assistant returns final reply to user
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "Done! CRM specialist added Priya Verma.",
                            }
                        }
                    ]
                },
            ),
        ]
    )

    hello = await client.post(
        f"/api/v1/ai/threads/{thread_id}/messages", headers=headers, json={"content": "hello"}
    )
    assert hello.status_code == 200
    assert hello.json()["reply"]["content"] == "Hello! How can I help you today?"

    routed = await client.post(
        f"/api/v1/ai/threads/{thread_id}/messages",
        headers=headers,
        json={"content": "Add CRM customer Priya Verma (priya@demo.in)"},
    )
    assert routed.status_code == 200
    assert "Priya Verma" in routed.json()["reply"]["content"]

    custs = await client.get("/api/v1/crm/customers", headers=headers)
    assert custs.json()["total"] == 1
    assert custs.json()["items"][0]["email"] == "priya@demo.in"


@respx.mock
async def test_litellm_multi_model_connection_test_and_agent_routing(
    client: httpx.AsyncClient,
    monkeypatch: object,
) -> None:
    from types import SimpleNamespace

    import litellm

    headers = await _setup_admin_and_google(client)

    # 1. Register a second LiteLLM model (Groq) without forcing base URL.
    groq_resp = await client.post(
        "/api/v1/ai/console/models",
        headers=headers,
        json={
            "name": "groq-qwen",
            "model_id": "groq/qwen/qwen3-32b",
            "api_base": "",
            "api_key": "gsk-test-123",
            "is_default": False,
            "params": {"provider": "groq"},
        },
    )
    assert groq_resp.status_code == 201
    groq_id = groq_resp.json()["id"]
    assert groq_resp.json()["has_api_key"] is True
    assert groq_resp.json()["is_default"] is False

    # 2. Mock litellm.acompletion and test saved Groq model connection.
    async def fake_acompletion(**kwargs: object) -> object:
        assert kwargs["model"] == "groq/qwen/qwen3-32b"
        assert "api_base" not in kwargs
        assert "temperature" not in kwargs
        assert litellm.drop_params is True
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="OK", tool_calls=[]))],
            usage=SimpleNamespace(prompt_tokens=4, completion_tokens=2),
        )

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)  # type: ignore[attr-defined]
    test_groq = await client.post(f"/api/v1/ai/console/models/{groq_id}/test", headers=headers)
    assert test_groq.status_code == 200
    assert test_groq.json()["ok"] is True
    assert test_groq.json()["reply"] == "OK"

    # 3. Assign groq-qwen specifically to general_assistant, then set as default & delete.
    await client.get("/api/v1/ai/agents", headers=headers)
    assign_resp = await client.patch(
        "/api/v1/ai/console/agents/general_assistant/model",
        headers=headers,
        json={"llm_model_id": groq_id},
    )
    assert assign_resp.status_code == 200
    assert assign_resp.json()["llm_model_id"] == groq_id

    default_resp = await client.post(
        f"/api/v1/ai/console/models/{groq_id}/default", headers=headers
    )
    assert default_resp.status_code == 200
    assert default_resp.json()["is_default"] is True

    del_resp = await client.delete(f"/api/v1/ai/console/models/{groq_id}", headers=headers)
    assert del_resp.status_code == 204


@respx.mock
async def test_stuck_run_recovery_and_manual_reset(
    client: httpx.AsyncClient,
    test_app: object,
) -> None:
    from datetime import UTC, datetime, timedelta

    from app.modules.hello_guy_ai.models.ai_models import Run

    headers = await _setup_admin_and_google(client)
    thread = (await client.post("/api/v1/ai/threads", headers=headers, json={})).json()
    tid = thread["id"]

    # Insert an orphaned stale queued run (> 15s old) directly into SQLite.
    sf = test_app.state.session_factory  # type: ignore[attr-defined]
    async with sf() as session:
        stale_at = datetime.now(UTC) - timedelta(minutes=3)
        session.add(
            Run(
                thread_id=tid,
                agent_id="general_assistant",
                status="running",
                created_at=stale_at,
                updated_at=stale_at,
            )
        )
        await session.commit()

    respx.post("https://api.openai.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "Recovered!"}}]},
        )
    )
    msg = await client.post(
        f"/api/v1/ai/threads/{tid}/messages", headers=headers, json={"content": "hi"}
    )
    assert msg.status_code == 200
    assert msg.json()["reply"]["content"] == "Recovered!"

    # Now insert a fresh active run and verify /reset clears it cleanly.
    async with sf() as session:
        session.add(Run(thread_id=tid, agent_id="general_assistant", status="running"))
        await session.commit()

    busy = await client.post(
        f"/api/v1/ai/threads/{tid}/messages", headers=headers, json={"content": "hi2"}
    )
    assert busy.status_code == 409

    reset = await client.post(f"/api/v1/ai/threads/{tid}/reset", headers=headers)
    assert reset.status_code == 200
    assert "Cleared 1" in reset.json()["message"]
