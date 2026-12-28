"""Omnichannel overview analytics, per-account bar breakdown, and awaiting-reply SLA queue."""

from datetime import UTC, datetime, time, timedelta
from typing import Any

from app.modules.channels.models.channel_models import ChannelAccount, ChannelContact

VALID_RANGES = (7, 30, 90)
_PLATFORMS = (
    "whatsapp",
    "instagram",
    "facebook",
    "telegram",
    "website",
    "email",
    "google_chat",
)
_PLATFORM_ALIASES = {"messenger": "facebook", "gmail": "email", "gchat": "google_chat"}


def normalize_days(days: int) -> int:
    """Clamp reporting window to supported 7/30/90 day ranges."""
    return days if days in VALID_RANGES else 30


def _as_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def format_wait_duration(seconds: int) -> tuple[str, str]:
    """Return (human wait label, urgency tier: urgent|warn|normal)."""
    if seconds < 60:
        return "Just now", "normal"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m", "normal"
    hours, rem_min = divmod(minutes, 60)
    if hours < 24:
        label = f"{hours}h {rem_min}m" if rem_min else f"{hours}h"
        return label, "warn"
    days, rem_hr = divmod(hours, 24)
    label = f"{days}d {rem_hr}h" if rem_hr else f"{days}d"
    return label, "urgent"


def _delta_pct(current: int, previous: int) -> int | None:
    if previous <= 0:
        return None
    return round((current - previous) * 100 / previous)


def _summarize_period(
    rows: list[tuple[int, int, str, str, datetime, int]],
    start: datetime,
    end: datetime,
    acct_platform: dict[int, str],
    website_message_rows: list[tuple[str, datetime]] | None = None,
) -> tuple[dict[str, int], dict[tuple[Any, str], int], dict[int, dict[str, Any]]]:
    """Summarize KPI totals, daily platform counts, and per-account counts."""
    kpis = {"total": 0, "received": 0, "sent": 0, "comments": 0}
    daily_counts: dict[tuple[Any, str], int] = {}
    per_acct: dict[int, dict[str, Any]] = {}

    # Rows are UTC-day buckets (midnight timestamps) with a message count.
    for aid, cid, direction, mtype, raw_dt, n in rows:
        dt = _as_utc(raw_dt)
        if not (start <= dt < end):
            continue
        kpis["total"] += n
        raw_plat = acct_platform.get(aid, "whatsapp")
        plat = _PLATFORM_ALIASES.get(raw_plat, raw_plat)
        daily_counts[(dt.date(), plat)] = daily_counts.get((dt.date(), plat), 0) + n
        acct_row = per_acct.setdefault(
            aid, {"received": 0, "sent": 0, "comments": 0, "people": set()}
        )
        acct_row["people"].add(cid)
        if mtype == "comment":
            kpis["comments"] += n
            acct_row["comments"] += n
        elif direction == "incoming":
            kpis["received"] += n
            acct_row["received"] += n
        elif direction == "outgoing":
            kpis["sent"] += n
            acct_row["sent"] += n

    for role, raw_dt in website_message_rows or ():
        dt = _as_utc(raw_dt)
        if not (start <= dt < end):
            continue
        kpis["total"] += 1
        daily_counts[(dt.date(), "website")] = daily_counts.get((dt.date(), "website"), 0) + 1
        if role == "user":
            kpis["received"] += 1
        elif role == "assistant":
            kpis["sent"] += 1

    return kpis, daily_counts, per_acct


def build_awaiting_queue(
    non_comment_rows: list[tuple[int, int, str, str, str, datetime]],
    contacts_by_id: dict[int, ChannelContact],
    accounts_by_id: dict[int, ChannelAccount],
    now: datetime,
) -> list[dict[str, Any]]:
    """Find contacts whose latest non-comment message is unanswered, sorted oldest-first."""
    grouped: dict[int, list[tuple[int, str, str, str, datetime]]] = {}
    for aid, cid, direction, mtype, text, raw_dt in non_comment_rows:
        grouped.setdefault(cid, []).append((aid, direction, mtype, text, _as_utc(raw_dt)))

    awaiting: list[dict[str, Any]] = []
    for cid, msgs in grouped.items():
        latest_aid, latest_dir, latest_type, latest_text, latest_dt = msgs[0]
        if latest_dir != "incoming":
            continue
        contact = contacts_by_id.get(cid)
        account = accounts_by_id.get(latest_aid)
        if contact is None or account is None:
            continue

        streak = 0
        oldest_unreplied_dt = latest_dt
        for _aid, direction, _mt, _txt, dt in msgs:
            if direction != "incoming":
                break
            streak += 1
            oldest_unreplied_dt = dt

        wait_sec = max(0, int((now - oldest_unreplied_dt).total_seconds()))
        wait_label, urgency = format_wait_duration(wait_sec)
        snippet = latest_text.strip() or f"[{latest_type or 'attachment'}]"
        awaiting.append(
            {
                "contact_id": cid,
                "contact_name": (
                    contact.name or contact.username or contact.phone or contact.external_user_id
                ),
                "username": contact.username,
                "account_id": account.id,
                "account_name": account.name,
                "platform": account.platform,
                "last_message_text": snippet,
                "last_inbound_at": oldest_unreplied_dt,
                "waiting_seconds": wait_sec,
                "wait_label": wait_label,
                "urgency": urgency,
                "unanswered_count": streak,
            }
        )

    awaiting.sort(key=lambda item: -item["waiting_seconds"])
    return awaiting


def _build_insights(
    *,
    days: int,
    cur: dict[str, int],
    before: dict[str, int],
    awaiting: list[dict[str, Any]],
    by_account: list[dict[str, Any]],
    totals_by_channel: dict[str, int],
    token_alerts: list[ChannelAccount],
) -> list[dict[str, str]]:
    """Produce prioritized plain-language takeaways for the Overview card."""
    items: list[dict[str, str]] = []
    if awaiting:
        oldest = awaiting[0]
        tone = "danger" if oldest["urgency"] == "urgent" else "warn"
        items.append(
            {
                "icon": "fa-solid fa-hourglass-half",
                "tone": tone,
                "text": (
                    f"{len(awaiting)} contact(s) waiting for a reply — "
                    f"oldest ({oldest['contact_name']}) unanswered for {oldest['wait_label']}."
                ),
            }
        )
    if token_alerts:
        items.append(
            {
                "icon": "fa-solid fa-key",
                "tone": "warn",
                "text": (
                    f"{len(token_alerts)} channel account(s) need token attention or verification."
                ),
            }
        )
    total = cur["total"]
    if total == 0:
        items.append(
            {
                "icon": "fa-regular fa-moon",
                "tone": "neutral",
                "text": f"No channel messages in the last {days} days yet.",
            }
        )
        return items

    delta = _delta_pct(total, before["total"])
    if delta is not None:
        word = "up" if delta >= 0 else "down"
        items.append(
            {
                "icon": (
                    "fa-solid fa-arrow-trend-up" if delta >= 0 else "fa-solid fa-arrow-trend-down"
                ),
                "tone": "ok" if delta >= 0 else "neutral",
                "text": (
                    f"Volume is {word} {abs(delta)}% vs the prior {days} days "
                    f"({before['total']} -> {total})."
                ),
            }
        )
    active_ch = [(k, v) for k, v in totals_by_channel.items() if v > 0]
    if active_ch:
        top_plat, top_val = max(active_ch, key=lambda kv: kv[1])
        pct = round(top_val * 100 / total)
        items.append(
            {
                "icon": "fa-solid fa-tower-broadcast",
                "tone": "neutral",
                "text": f"{top_plat.title()} generated {pct}% ({top_val}) of channel messages.",
            }
        )
    if len(by_account) > 1 and by_account[0]["total"] > 0:
        lead = by_account[0]
        pct = round(lead["total"] * 100 / total)
        items.append(
            {
                "icon": "fa-solid fa-chart-column",
                "tone": "neutral",
                "text": f'"{lead["name"]}" handled {pct}% of all account traffic.',
            }
        )
    return items


def assemble_overview_payload(
    *,
    days: int,
    accounts: list[ChannelAccount],
    window_rows: list[tuple[int, int, str, str, datetime, int]],
    non_comment_rows: list[tuple[int, int, str, str, str, datetime]],
    directory_rows: list[tuple[ChannelContact, ChannelAccount, int]],
    recent_rows: list[tuple[Any, ChannelContact, ChannelAccount]],
    new_contacts_cur: int,
    new_contacts_prev: int,
    dm_cur: dict[str, int],
    dm_prev: dict[str, int],
    pending_approvals_count: int,
    website_message_rows: list[tuple[str, datetime]] | None = None,
    website_sessions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble full Channels Overview dashboard dictionary."""
    days = normalize_days(days)
    now = datetime.now(UTC)
    today = now.date()
    first_day = today - timedelta(days=days - 1)
    start = datetime.combine(first_day, time.min, tzinfo=UTC)
    prev_start = start - timedelta(days=days)

    accounts_by_id = {a.id: a for a in accounts}
    acct_platform = {a.id: a.platform for a in accounts}
    contacts_by_id = {c.id: c for c, _acc, _cnt in directory_rows}

    cur, daily_counts, per_acct = _summarize_period(
        window_rows, start, now + timedelta(seconds=1), acct_platform, website_message_rows
    )
    before, _, _ = _summarize_period(
        window_rows, prev_start, start, acct_platform, website_message_rows
    )

    awaiting = build_awaiting_queue(non_comment_rows, contacts_by_id, accounts_by_id, now)
    awaiting_by_acct: dict[int, int] = {}
    awaiting_by_contact: dict[int, dict[str, Any]] = {}
    for row in awaiting:
        aid = int(row["account_id"])
        awaiting_by_acct[aid] = awaiting_by_acct.get(aid, 0) + 1
        awaiting_by_contact[int(row["contact_id"])] = row

    day_list = [first_day + timedelta(days=i) for i in range(days)]
    daily_labels = [d.strftime("%d %b") for d in day_list]
    daily_series = {
        plat: [daily_counts.get((d, plat), 0) for d in day_list] for plat in _PLATFORMS
    }
    totals_by_channel = {plat: sum(vals) for plat, vals in daily_series.items()}

    by_account: list[dict[str, Any]] = []
    for acc in accounts:
        agg = per_acct.get(acc.id, {"received": 0, "sent": 0, "comments": 0, "people": set()})
        total_acc = int(agg["received"]) + int(agg["sent"]) + int(agg["comments"])
        by_account.append(
            {
                "id": acc.id,
                "name": acc.name,
                "platform": acc.platform,
                "is_active": acc.is_active,
                "token_health": acc.token_health,
                "received": int(agg["received"]),
                "sent": int(agg["sent"]),
                "comments": int(agg["comments"]),
                "total": total_acc,
                "people": len(agg["people"]),
                "awaiting": awaiting_by_acct.get(acc.id, 0),
            }
        )
    by_account.sort(key=lambda item: (-item["total"], -item["awaiting"], item["id"]))
    max_acct = max((item["total"] for item in by_account), default=0) or 1
    for item in by_account:
        item["bar_pct"] = round(item["total"] * 100 / max_acct) if item["total"] else 0

    kpis: list[dict[str, Any]] = [
        {
            "key": "awaiting",
            "label": "Awaiting Reply",
            "value": len(awaiting),
            "delta": None,
            "abs_delta": None,
            "tone": "danger" if awaiting else "ok",
            "caption": (
                f"Oldest: {awaiting[0]['wait_label']}" if awaiting else "All chats answered"
            ),
        },
        {
            "key": "total",
            "label": "Total Messages",
            "value": cur["total"],
            "delta": _delta_pct(cur["total"], before["total"]),
            "caption": f"Last {days} days",
        },
        {
            "key": "received",
            "label": "Received DMs",
            "value": cur["received"],
            "delta": _delta_pct(cur["received"], before["received"]),
            "caption": "Inbound customer msgs",
        },
        {
            "key": "sent",
            "label": "Replies Sent",
            "value": cur["sent"],
            "delta": _delta_pct(cur["sent"], before["sent"]),
            "caption": "Team & automated",
        },
        {
            "key": "contacts",
            "label": "New Contacts",
            "value": new_contacts_cur,
            "delta": _delta_pct(new_contacts_cur, new_contacts_prev),
            "caption": f"{len(directory_rows)} total active",
        },
        {
            "key": "autodm",
            "label": "Auto-DMs Sent",
            "value": dm_cur.get("sent", 0),
            "delta": _delta_pct(dm_cur.get("sent", 0), dm_prev.get("sent", 0)),
            "caption": f"{cur['comments']} comments tracked",
        },
    ]
    for k in kpis:
        k["abs_delta"] = abs(k["delta"]) if k["delta"] is not None else None

    token_alerts = [
        a
        for a in accounts
        if a.is_active
        and (a.token_health in ("missing", "invalid", "expired", "expiring") or a.missing_scopes)
    ]

    directory = [
        {
            "contact": c,
            "account": acc,
            "msg_count": cnt,
            "awaiting": awaiting_by_contact.get(c.id),
        }
        for c, acc, cnt in directory_rows
    ]
    recent_messages = [
        {"message": m, "contact": c, "account": acc} for m, c, acc in recent_rows
    ]
    insights = _build_insights(
        days=days,
        cur=cur,
        before=before,
        awaiting=awaiting,
        by_account=by_account,
        totals_by_channel=totals_by_channel,
        token_alerts=token_alerts,
    )

    ws_list = list(website_sessions or [])
    website_stats = {
        "total_sessions": len(ws_list),
        "waiting_human": sum(1 for s in ws_list if s.get("needs_human")),
        "leads_captured": sum(1 for s in ws_list if s.get("customer_id") is not None),
    }

    return {
        "days": days,
        "ranges": VALID_RANGES,
        "first_day": first_day,
        "today": today,
        "kpis": kpis,
        "awaiting_replies": awaiting,
        "awaiting_count": len(awaiting),
        "by_account": by_account,
        "daily_chart": {"labels": daily_labels, "series": daily_series},
        "totals_by_channel": totals_by_channel,
        "token_alerts": token_alerts,
        "insights": insights,
        "directory": directory,
        "recent_messages": recent_messages,
        "pending_approvals_count": pending_approvals_count,
        "website_sessions": ws_list,
        "website_stats": website_stats,
    }
