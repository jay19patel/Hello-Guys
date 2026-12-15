"""Integration tests for Phase 2 CMS Public/Studio API and AI Knowledge Base sync."""

import json

import httpx
import respx


async def _admin_headers(client: httpx.AsyncClient) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/register",
        json={"username": "cmsadmin", "password": "StrongPassword!123"},
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"username": "cmsadmin", "password": "StrongPassword!123"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    await client.patch("/api/v1/ai/console/settings", headers=headers, json={"ai_enabled": True})
    return headers


@respx.mock
async def test_cms_public_etag_engagement_and_ai_knowledge_sync(
    client: httpx.AsyncClient,
) -> None:
    headers = await _admin_headers(client)

    # 1. Create Solution, FAQ, and BlogPost -> triggers automatic 'company-public' KB sync.
    sol = await client.post(
        "/api/v1/cms/studio/solutions",
        headers=headers,
        json={
            "title": "Autonomous AI CRM Suite",
            "summary": "24/7 AI sales & Google Workspace automation",
            "tech_stack": ["FastAPI", "Next.js", "SQLite"],
        },
    )
    assert sol.status_code == 201

    faq = await client.post(
        "/api/v1/cms/studio/faqs",
        headers=headers,
        json={
            "question": "How fast do you deliver MVP?",
            "answer": "We ship production FastAPI + Next.js MVPs in 14 days.",
        },
    )
    assert faq.status_code == 201

    blog = await client.post(
        "/api/v1/cms/studio/blog",
        headers=headers,
        json={
            "title": "Why Clean Architecture Matters",
            "excerpt": "SOLID FastAPI guide",
            "content": "Dependency inversion separates business logic from transport.",
            "tags": ["fastapi", "architecture"],
        },
    )
    assert blog.status_code == 201
    slug = blog.json()["slug"]

    # 2. Public ETag conditional GET (304 Not Modified on matching If-None-Match).
    overview1 = await client.get("/api/v1/cms/public/home-overview")
    assert overview1.status_code == 200
    etag = overview1.headers["etag"]
    overview304 = await client.get(
        "/api/v1/cms/public/home-overview", headers={"If-None-Match": etag}
    )
    assert overview304.status_code == 304

    # 3. Blog engagement: view increment, like toggle, comment + 15s cooldown enforcement.
    read_blog = await client.get(f"/api/v1/cms/public/blog/{slug}")
    assert read_blog.json()["views_count"] == 1

    like1 = await client.post(f"/api/v1/cms/public/blog/{slug}/like")
    assert like1.status_code == 200
    assert like1.json() == {"liked": True, "likes_count": 1}

    comment1 = await client.post(
        f"/api/v1/cms/public/blog/{slug}/comments",
        json={"author_name": "Visitor", "body": "Great guide!"},
    )
    assert comment1.status_code == 201

    comment_too_fast = await client.post(
        f"/api/v1/cms/public/blog/{slug}/comments",
        json={"author_name": "Visitor", "body": "Second fast comment"},
    )
    assert comment_too_fast.status_code == 429

    # 4. Register LLM model & verify website_assistant retrieves live CMS FAQ via search_knowledge.
    await client.post(
        "/api/v1/ai/console/models",
        headers=headers,
        json={
            "name": "gpt-cms-test",
            "kind": "chat",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-test-key",
            "is_default": True,
        },
    )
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
                                        "id": "tc_kb",
                                        "type": "function",
                                        "function": {
                                            "name": "search_knowledge",
                                            "arguments": json.dumps(
                                                {"query": "deliver MVP 14 days"}
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 15},
                },
            ),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "We deliver FastAPI + Next.js MVPs in 14 days.",
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 18},
                },
            ),
        ]
    )

    pub_thread = await client.post("/api/v1/ai/public/threads", json={"title": "Homepage Visitor"})
    assert pub_thread.status_code == 201
    pub_tid = pub_thread.json()["id"]

    pub_reply = await client.post(
        f"/api/v1/ai/public/threads/{pub_tid}/messages",
        json={"content": "How fast do you ship an MVP?"},
    )
    assert pub_reply.status_code == 200
    assert pub_reply.json()["mode"] == "ai"
    assert "14 days" in pub_reply.json()["reply"]["content"]

    # Visitors never see tool rows; staff (admin) see the tool output with the CMS FAQ content.
    msgs = await client.get(f"/api/v1/ai/public/threads/{pub_tid}/messages")
    assert all(m["role"] in ("user", "assistant") for m in msgs.json())
    staff_msgs = await client.get(f"/api/v1/ai/threads/{pub_tid}/messages", headers=headers)
    tool_msgs = [m for m in staff_msgs.json() if m["role"] == "tool"]
    assert tool_msgs and "14 days" in tool_msgs[0]["content"]
