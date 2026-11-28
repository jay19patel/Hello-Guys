"""Smart AI Meeting Room service: specialist agent discovery, optimal routing, and dispatch."""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from uuid import UUID

import litellm

from hello_guy_ai.services import chat

logger = logging.getLogger(__name__)

# Distinct voices & meeting roles for specialist agents (never one monolithic agent).
AGENT_PROFILES: dict[str, dict[str, str]] = {
    "general_assistant": {
        "role": "Host & General Chat",
        "voice": "en-GB-SoniaNeural",
        "accent": "#6366f1",
    },
    "sales_assistant": {
        "role": "Sales & CRM Lead",
        "voice": "en-GB-RyanNeural",
        "accent": "#4f46e5",
    },
    "site_analyst": {
        "role": "Website & Traffic Analyst",
        "voice": "en-GB-SoniaNeural",
        "accent": "#0ea5e9",
    },
    "ops_analyst": {
        "role": "Ops & Project Analyst",
        "voice": "en-IN-PrabhatNeural",
        "accent": "#10b981",
    },
    "content_writer": {
        "role": "Content Strategist",
        "voice": "en-IN-NeerjaNeural",
        "accent": "#f59e0b",
    },
}

DEFAULT_EXCLUDED_IDS = {"website_assistant", "hello_guy"}
_BRIEFING_RE = re.compile(
    r"\b(all\s+agents?|everyone|full\s+briefing|daily\s+briefing|standup|sab\s+log|sabhi|all\s+report|team\s+report)\b",
    re.IGNORECASE,
)
_KEYWORD_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("sales_assistant", re.compile(r"\b(lead|leads|opportunit|crm|client|customer|deal|sales|inquiry|inquiries|follow[- ]?up|meeting)\b", re.I)),
    ("site_analyst", re.compile(r"\b(site|website|blog|views|traffic|seo|faq|content|popular|project\s+portfolio)\b", re.I)),
    ("content_writer", re.compile(r"\b(write|draft|article|topic|post\s+idea|case\s+study|copy)\b", re.I)),
    ("ops_analyst", re.compile(r"\b(pms|task|tasks|sprint|overdue|reminder|notification|ops|operation|database|ai\s+run|analytics)\b", re.I)),
    ("general_assistant", re.compile(r"\b(hi|hello|hey|how\s+are\s+you|kaise\s+ho|kem\s+cho|date|time|today|tarikh|samay|weather|joke|who\s+are\s+you)\b", re.I)),
]


def list_meeting_agents(user: Any) -> list[dict[str, str]]:
    """Return specialist agents available to join the AI meeting room."""
    assistants = chat.list_assistants(user)
    specialists = [a for a in assistants if a["id"] not in DEFAULT_EXCLUDED_IDS]
    if not specialists:
        specialists = assistants

    result: list[dict[str, str]] = []
    for item in specialists:
        profile = AGENT_PROFILES.get(item["id"], {})
        result.append(
            {
                "id": item["id"],
                "name": item["name"],
                "description": item.get("description", ""),
                "role": profile.get("role", "Specialist Agent"),
                "voice": profile.get("voice", "en-GB-SoniaNeural"),
                "accent": profile.get("accent", "#6366f1"),
            }
        )
    return result


def _keyword_route(message: str, available_ids: list[str]) -> tuple[list[str], str]:
    """Deterministic fallback router when LLM classification is unavailable."""
    if _BRIEFING_RE.search(message):
        briefing_ids = [aid for aid in ("sales_assistant", "site_analyst", "ops_analyst") if aid in available_ids]
        return (briefing_ids or available_ids, "Full team briefing requested")

    matched: list[str] = []
    for agent_id, pattern in _KEYWORD_RULES:
        if agent_id in available_ids and pattern.search(message):
            matched.append(agent_id)
    if matched:
        return (matched, "Matched specialist by topic keywords")

    default_id = "general_assistant" if "general_assistant" in available_ids else available_ids[0]
    return ([default_id], "Routed to General Assistant")


def _llm_route(message: str, agents: list[dict[str, str]]) -> tuple[list[str], str] | None:
    """Use the configured chat LLM to pick the optimal specialist(s) for a query."""
    try:
        from hello_guy_ai.models import LLMModel
        from hello_guy_ai.services.agents import llm_settings

        model_obj = LLMModel.default()
        if model_obj is None:
            return None
        model_id, llm_kwargs = llm_settings(model_obj, temperature=0.0)
    except Exception:
        logger.debug("LLM router config unavailable; using keyword fallback", exc_info=True)
        return None

    roster = "\n".join(f"- {a['id']}: {a['name']} ({a['role']}) — {a['description']}" for a in agents)
    prompt = (
        "You are an optimal AI Meeting Router. Pick the 1 best specialist agent (or multiple ONLY if the user asks "
        "for a full team briefing/standup/all reports) to answer the user's message.\n"
        f"Available agents:\n{roster}\n\n"
        f"User message: {message}\n\n"
        'Respond ONLY with valid JSON: {"targets": ["agent_id"], "reason": "short 5-word reason"}'
    )
    try:
        resp = litellm.completion(
            model=model_id,
            messages=[{"role": "user", "content": prompt}],
            timeout=6,
            **llm_kwargs,
        )
        raw = str(resp.choices[0].message.content or "").strip()
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if not match:
            return None
        parsed = json.loads(match.group(0))
        valid_ids = {a["id"] for a in agents}
        targets = [t for t in parsed.get("targets", []) if t in valid_ids]
        if not targets:
            return None
        reason = str(parsed.get("reason") or "Routed by AI").strip()[:120]
        return (targets, reason)
    except Exception:
        logger.debug("LLM router call failed; using keyword fallback", exc_info=True)
        return None


def route_query(
    user: Any,
    message: str,
    agent_ids: list[str] | None = None,
    mode: str = "auto",
) -> tuple[list[dict[str, str]], str]:
    """Select which specialist agent(s) should respond and explain why."""
    available = list_meeting_agents(user)
    if not available:
        raise ValueError("No meeting agents are available for your account.")

    if agent_ids:
        allowed = set(agent_ids)
        filtered = [a for a in available if a["id"] in allowed]
        if filtered:
            available = filtered

    by_id = {a["id"]: a for a in available}
    available_ids = [a["id"] for a in available]

    if mode == "all":
        return (available, "All meeting agents reporting")

    if mode != "auto":
        if mode not in by_id:
            raise ValueError(f"Agent '{mode}' is not available in this meeting.")
        return ([by_id[mode]], f"Directed to {by_id[mode]['name']}")

    routed = _llm_route(message, available)
    if routed is None:
        target_ids, reason = _keyword_route(message, available_ids)
    else:
        target_ids, reason = routed

    return ([by_id[aid] for aid in target_ids if aid in by_id], reason)


def dispatch_meeting_turn(
    user: Any,
    message: str,
    *,
    mode: str = "auto",
    agent_ids: list[str] | None = None,
    thread_map: dict[str, str] | None = None,
    timezone: str = "",
) -> dict[str, Any]:
    """Route a user question to the right specialist(s) and start their SSE runs."""
    targets, reason = route_query(user, message, agent_ids=agent_ids, mode=mode)
    existing_threads = thread_map or {}
    dispatches: list[dict[str, Any]] = []

    for agent in targets:
        aid = agent["id"]
        raw_tid = existing_threads.get(aid)
        thread = None
        if raw_tid:
            try:
                thread = chat.get_thread(user, UUID(str(raw_tid)))
            except Exception:
                thread = None
        if thread is None:
            thread = chat.create_thread(user, aid, f"Meeting · {agent['name']}")

        prompt = message
        if len(targets) > 1:
            prompt = (
                f"[Team Meeting Request] {message}\n"
                f"Give ONLY your own department's concise spoken-friendly report as {agent['name']} ({agent['role']})."
            )

        msg, run = chat.post_message(user, thread, prompt, timezone)
        dispatches.append(
            {
                "agent_id": aid,
                "agent_name": agent["name"],
                "role": agent["role"],
                "voice": agent["voice"],
                "accent": agent["accent"],
                "thread_id": str(thread.pk),
                "run_id": str(run.pk),
                "message_id": msg.pk,
                "stream_url": chat.stream_url(run),
            }
        )

    return {"mode": mode, "reason": reason, "dispatches": dispatches}
