"""Staff try the website chat as a visitor: same bot and Inbox, plus what happened behind it."""

import json

import httpx
import respx
from tests.helpers import auth_headers, web_login

DEMO = "/api/v1/ai/demo/threads"


def _llm_reply(message: dict[str, object], prompt: int, completion: int) -> httpx.Response:
    usage = {"prompt_tokens": prompt, "completion_tokens": completion}
    return httpx.Response(200, json={"choices": [{"message": message}], "usage": usage})


@respx.mock
async def test_demo_chat_shows_bot_reply_and_its_tool_calls(client: httpx.AsyncClient) -> None:
    headers = await auth_headers(client, "demoadmin")
    await client.patch("/api/v1/ai/console/settings", headers=headers, json={"ai_enabled": True})
    await client.post(
        "/api/v1/ai/console/models",
        headers=headers,
        json={
            "name": "gpt-demo",
            "kind": "chat",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-test-key",
            "is_default": True,
        },
    )
    search = {
        "id": "tc_kb",
        "type": "function",
        "function": {"name": "search_knowledge", "arguments": json.dumps({"query": "pricing"})},
    }
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        side_effect=[
            _llm_reply({"role": "assistant", "content": "", "tool_calls": [search]}, 50, 15),
            _llm_reply({"role": "assistant", "content": "Bots start at INR 25,000."}, 80, 18),
        ]
    )

    thread = await client.post(DEMO, headers=headers, json={"title": "Priya from Pune"})
    assert thread.status_code == 201
    assert thread.json()["title"] == "Demo · Priya from Pune"
    tid = thread.json()["id"]

    resp = await client.post(
        f"{DEMO}/{tid}/messages", headers=headers, json={"content": "How much is a chatbot?"}
    )
    body = resp.json()
    assert (resp.status_code, body["mode"]) == (200, "ai")
    assert body["reply"]["content"] == "Bots start at INR 25,000."
    assert [s["tool"] for s in body["debug"]["steps"]] == ["search_knowledge"]
    assert body["debug"]["tokens"] > 0
    assert body["debug"]["error"] == ""

    # The demo chat is a normal website chat for the team.
    inbox = await client.get("/api/v1/inbox", headers=headers)
    assert any(item.get("title") == "Demo · Priya from Pune" for item in inbox.json())


async def test_demo_chat_explains_why_the_bot_stayed_quiet(client: httpx.AsyncClient) -> None:
    headers = await auth_headers(client, "demoagent", "Agent")  # AI is off by default

    tid = (await client.post(DEMO, headers=headers, json={"title": "Rahul"})).json()["id"]
    resp = await client.post(f"{DEMO}/{tid}/messages", headers=headers, json={"content": "Hi"})
    body = resp.json()
    assert (body["mode"], body["reason"], body["reply"]) == ("human_queue", "ai_off", None)
    assert body["debug"]["steps"] == []

    # The public widget contract is unchanged: no staff-only fields.
    public = await client.post(f"/api/v1/ai/public/threads/{tid}/messages", json={"content": "Hey"})
    assert public.json() == {"ok": True, "mode": "human_queue", "reply": None}


async def test_demo_is_staff_only_and_page_renders(client: httpx.AsyncClient) -> None:
    assert (await client.post(DEMO, json={"title": "x"})).status_code == 401
    viewer = await auth_headers(client, "demoviewer", "Viewer")
    assert (await client.post(DEMO, headers=viewer, json={"title": "x"})).status_code == 403

    await web_login(client, "demopage")
    page = await client.get("/chats/website-demo")
    assert page.status_code == 200
    assert "websiteChatDemo(" in page.text
    assert "Priya from Pune" in page.text
