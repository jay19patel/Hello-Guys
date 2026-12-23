"""Follow-up service with Hinglish/English quick-todo parser and recurrence roll-forward."""

import calendar
import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from app.core.base_service import BaseService
from app.core.config import get_settings
from app.core.exceptions import ValidationError
from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.workspace_ops.exceptions import FollowUpNotFoundError, FollowUpTransitionError
from app.modules.workspace_ops.models.followup import FollowUp, FollowUpChannel
from app.modules.workspace_ops.repositories.followup_repository import (
    FollowUpChannelRepository,
    FollowUpRepository,
)
from app.modules.workspace_ops.services.notification_service import NotificationService, safe_url
from app.shared.schemas import Page, PageParams
from app.shared.text_utils import slugify

KINDS = ("todo", "follow_up", "call", "meeting", "payment")
PRIORITIES = ("low", "normal", "high", "urgent")
RECURRENCES = ("", "daily", "weekdays", "weekly", "monthly")
MAX_REMIND_MINUTES = 24 * 60
EDITABLE_FIELDS = (
    "title",
    "note",
    "due_at",
    "priority",
    "kind",
    "channel_id",
    "assigned_to_id",
    "remind_before_minutes",
    "recurrence",
    "related_label",
    "related_url",
)


def local_tz() -> tzinfo:
    return ZoneInfo(get_settings().timezone)


def as_utc(value: datetime | None, tz: tzinfo | None = None) -> datetime | None:
    """Normalise to aware UTC. Naive values are read as `tz` wall-clock (UTC when tz is None).

    SQLite drops offsets on write, so everything stored must already be UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=tz or UTC).astimezone(UTC)
    return value.astimezone(UTC)


def next_occurrence(
    due_at: datetime, recurrence: str, *, now: datetime | None = None, tz: tzinfo | None = None
) -> datetime | None:
    """Next due time for a repeating item, always in the future (skips missed periods)."""
    zone = tz or local_tz()
    ref = now or datetime.now(UTC)
    nxt = as_utc(due_at).astimezone(zone)  # type: ignore[union-attr]
    anchor_day = nxt.day  # "every 31st" stays on the 31st when the month allows
    while nxt <= ref:
        if recurrence == "daily":
            nxt += timedelta(days=1)
        elif recurrence == "weekdays":
            wd = nxt.weekday()
            nxt += timedelta(days=3 if wd == 4 else 2 if wd == 5 else 1)
        elif recurrence == "weekly":
            nxt += timedelta(weeks=1)
        elif recurrence == "monthly":
            month = nxt.month % 12 + 1
            year = nxt.year + (nxt.month == 12)
            nxt = nxt.replace(
                year=year, month=month, day=min(anchor_day, calendar.monthrange(year, month)[1])
            )
        else:
            return None
    return nxt.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ParsedQuickTodo:
    """Structured follow-up extracted from free-form text."""

    title: str
    kind: str
    priority: str
    due_at: datetime
    recurrence: str = ""


_DAY_WORDS = {
    "day after tomorrow": 2,
    "today": 0,
    "aaj": 0,
    "tonight": 0,
    "tomorrow": 1,
    "tmrw": 1,
    "kal": 1,
    "parso": 2,
}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_TIME_RE = re.compile(r"\b(?:at\s+)?(\d{1,2})(?:([:.])(\d{2}))?\s*(am|pm|baje)?\b", re.I)
_PART_OF_DAY = {
    "tonight": time(20, 0),
    "raat": time(21, 0),
    "night": time(21, 0),
    "shaam": time(18, 0),
    "evening": time(18, 0),
    "dopahar": time(14, 0),
    "afternoon": time(14, 0),
    "subah": time(9, 30),
    "morning": time(9, 30),
}
_RECURRENCE_RE = [
    ("weekdays", re.compile(r"\b(?:every\s+weekday|weekdays|on\s+weekdays)\b", re.I)),
    ("daily", re.compile(r"\b(?:every\s*day|daily|roz(?:ana)?|har\s+din)\b", re.I)),
    ("weekly", re.compile(r"\b(?:every\s+week|weekly|har\s+hafte)\b", re.I)),
    ("monthly", re.compile(r"\b(?:every\s+month|monthly|har\s+mahine)\b", re.I)),
]
# "!urgent" style flags only set priority; they never belong in the title.
_FLAG_RE = re.compile(r"(?<!\w)!(?:urgent|asap|high|important|low|normal)\b", re.I)
_EVENING_WORDS = ("tonight", "raat", "night", "shaam", "evening", "dopahar", "afternoon")


class QuickTodoParser:
    """Rule-based English/Hindi/Hinglish one-line parser (port of Django parse_quick_todo_locally).

    Dates/times are read in the workspace timezone; due defaults to the next full hour."""

    def __init__(self, tz: tzinfo | None = None) -> None:
        self._tz = tz

    def parse(self, raw_text: str, *, now: datetime | None = None) -> ParsedQuickTodo:
        tz = self._tz or local_tz()
        ref = (now or datetime.now(UTC)).astimezone(tz)
        text = raw_text.strip()
        lower = text.lower()
        words = _FLAG_RE.sub("", text)
        recurrence = ""
        for name, pattern in _RECURRENCE_RE:
            if pattern.search(words):
                recurrence = name
                words = pattern.sub("", words)
                break

        day = None
        for word, offset in _DAY_WORDS.items():
            if re.search(rf"\b{word}\b", lower):
                day = ref.date() + timedelta(days=offset)
                words = re.sub(rf"\b{word}\b", "", words, flags=re.I)
                break
        if day is None:
            for i, name in enumerate(_WEEKDAYS):
                if m := re.search(rf"\b(?:on\s+|next\s+)?{name}\b", words, re.I):
                    day = ref.date() + timedelta(days=(i - ref.weekday()) % 7 or 7)
                    words = words[: m.start()] + words[m.end() :]
                    break

        at = None
        evening = any(re.search(rf"\b{w}\b", lower) for w in _EVENING_WORDS)
        morning = any(re.search(rf"\b{w}\b", lower) for w in ("subah", "morning"))
        for m in _TIME_RE.finditer(words):
            hour, sep, minute = int(m.group(1)), m.group(2), int(m.group(3) or 0)
            suffix = (m.group(4) or "").lower()
            has_at = m.group(0).lower().startswith("at")
            if not suffix and not has_at and sep != ":":
                continue  # "2 invoices" or "2.50 lakh" is not a time
            if hour > 23 or minute > 59:
                continue
            if suffix == "pm" and hour < 12:
                hour += 12
            elif suffix == "am" and hour == 12:
                hour = 0
            elif (
                suffix in ("", "baje")
                and 1 <= hour <= 11
                and not morning
                and (evening or hour <= 7)
            ):
                hour += 12  # "at 5" / "3 baje" / "shaam 8" in office talk mean PM
            at = time(hour, minute)
            words = words[: m.start()] + words[m.end() :]
            break
        if at is None:
            for word, part_time in _PART_OF_DAY.items():
                if re.search(rf"\b{word}\b", lower):
                    at = part_time
                    break
        for word in _PART_OF_DAY:
            words = re.sub(rf"\b{word}\b", "", words, flags=re.I)

        if day is None and at is None:
            due = (ref + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        else:
            due = datetime.combine(day or ref.date(), at or time(10, 0), tzinfo=tz)
            if (day is None or day == ref.date()) and due <= ref:
                # A time already gone today means the next one; never create an overdue item.
                due += timedelta(days=1)

        kind = "todo"
        if any(w in lower for w in ("call", "phone", "baat")):
            kind = "call"
        elif any(w in lower for w in ("meet", "zoom", "gmeet")):
            kind = "meeting"
        elif any(w in lower for w in ("pay", "invoice", "paisa")):
            kind = "payment"
        elif "follow" in lower:
            kind = "follow_up"

        priority = "normal"
        if any(re.search(rf"\b{w}\b", lower) for w in ("urgent", "asap", "turant", "abhi")):
            priority = "urgent"
        elif any(re.search(rf"\b{w}\b", lower) for w in ("high", "important", "zaroori")):
            priority = "high"

        title = re.sub(r"\s{2,}", " ", words).strip(" ,.-") or text
        return ParsedQuickTodo(
            title=(title[:1].upper() + title[1:])[:240],
            kind=kind,
            priority=priority,
            due_at=due.astimezone(UTC),
            recurrence=recurrence,
        )


class FollowUpService(BaseService):
    """Manages FollowUps, channels, quick parsing, and completion recurrence."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        followups: FollowUpRepository,
        channels: FollowUpChannelRepository,
        notifier: NotificationService | None = None,
        parser: QuickTodoParser | None = None,
        tz: tzinfo | None = None,
    ) -> None:
        self._uow = uow
        self._repo = followups
        self._channels = channels
        self._notifier = notifier
        self._tz = tz or local_tz()
        self._parser = parser or QuickTodoParser(self._tz)

    @staticmethod
    def visible_to(actor: AuthenticatedPrincipal) -> int | None:
        """Admins see every follow-up (None); everyone else only their own."""
        return None if actor.role == UserRole.ADMIN else actor.user_id

    # ---- channels ----

    async def list_channels(self, *, include_inactive: bool = False) -> list[FollowUpChannel]:
        return list(await self._channels.list_all(include_inactive=include_inactive))

    async def create_channel(
        self, *, name: str, icon: str, color: str, actor: AuthenticatedPrincipal
    ) -> FollowUpChannel:
        """Get-or-create by slug/name (Django parity); re-activates an archived channel."""
        cleaned = name.strip()[:80]
        slug = slugify(cleaned)[:80]
        if not slug:
            raise ValidationError("Channel name must contain letters or digits.")
        existing = await self._channels.get_by_slug_or_name(slug, cleaned)
        if existing is not None:
            if not existing.is_active:
                existing.is_active = True
                await self._uow.commit()
            return existing
        channel = FollowUpChannel(
            name=cleaned, slug=slug, icon=icon[:40], color=color[:24], created_by_id=actor.user_id
        )
        await self._channels.add(channel)
        await self._uow.commit()
        return channel

    async def toggle_channel(self, channel_id: int) -> FollowUpChannel:
        channel = await self._channels.get_by_id(channel_id)
        if channel is None:
            raise FollowUpNotFoundError(f"Channel {channel_id} not found.")
        channel.is_active = not channel.is_active
        await self._uow.commit()
        return channel

    # ---- follow-ups ----

    async def _validate_refs(self, *, channel_id: int | None, assigned_to_id: int | None) -> None:
        if channel_id is not None and not await self._channels.is_active_channel(channel_id):
            raise ValidationError(
                "Pick an active follow-up channel.", code="workspace.invalid_channel"
            )
        if assigned_to_id is not None and not await self._repo.is_team_member(assigned_to_id):
            raise ValidationError(
                "Follow-ups can only be assigned to active Admin/Agent users.",
                code="workspace.invalid_assignee",
            )

    async def create_follow_up(
        self,
        *,
        title: str,
        note: str = "",
        kind: str = "todo",
        source: str = "manual",
        priority: str = "normal",
        due_at: datetime | None = None,
        recurrence: str = "",
        remind_before_minutes: int = 15,
        channel_id: int | None = None,
        assigned_to_id: int | None = None,
        created_by_id: int | None = None,
        related_label: str = "",
        related_url: str = "",
        entity_type: str = "",
        entity_id: str = "",
        commit: bool = True,
        validate_refs: bool = True,
    ) -> FollowUp:
        if validate_refs:
            await self._validate_refs(channel_id=channel_id, assigned_to_id=assigned_to_id)
        item = FollowUp(
            title=(title.strip() or "Follow-up")[:240],
            note=note.strip()[:2000],
            kind=kind if kind in KINDS else "todo",
            source=source[:32],
            priority=priority if priority in PRIORITIES else "normal",
            due_at=as_utc(due_at, self._tz),
            recurrence=recurrence if recurrence in RECURRENCES else "",
            remind_before_minutes=max(0, min(int(remind_before_minutes or 0), MAX_REMIND_MINUTES)),
            channel_id=channel_id,
            assigned_to_id=assigned_to_id,
            created_by_id=created_by_id,
            related_label=related_label.strip()[:160],
            related_url=safe_url(related_url)[:500],
            entity_type=entity_type[:64],
            entity_id=entity_id[:64],
        )
        await self._repo.add(item)
        if commit:
            await self._uow.commit()
            if self._notifier is not None and assigned_to_id is not None:
                await self._notifier.notify(
                    user_ids=[assigned_to_id],
                    title=f"Follow-up: {item.title}",
                    body=item.note or f"Priority: {item.priority} · Kind: {item.kind}",
                    url=item.related_url or "/my-day/follow-ups",
                    category="follow_up",
                    level="warning" if item.priority in ("urgent", "high") else "info",
                    metadata={"followup_id": item.id, "priority": item.priority},
                    commit=True,
                )
        return item

    async def quick_add(self, *, text: str, actor: AuthenticatedPrincipal) -> FollowUp:
        parsed = self._parser.parse(text)
        return await self.create_follow_up(
            title=parsed.title,
            kind=parsed.kind,
            priority=parsed.priority,
            due_at=parsed.due_at,
            recurrence=parsed.recurrence,
            assigned_to_id=actor.user_id,
            created_by_id=actor.user_id,
            source="quick_add",
            validate_refs=False,
        )

    async def list_follow_ups(
        self,
        *,
        actor: AuthenticatedPrincipal,
        assigned_to_id: int | None = None,
        status: str | None = None,
        priority: str | None = None,
        channel_id: int | None = None,
        query: str | None = None,
        params: PageParams,
    ) -> Page[FollowUp]:
        items, total = await self._repo.list_filtered(
            visible_to_user_id=self.visible_to(actor),
            assigned_to_id=assigned_to_id,
            status=status,
            priority=priority,
            channel_id=channel_id,
            query=query,
            tz=self._tz,
            offset=params.offset,
            limit=params.page_size,
        )
        return self.paginate(list(items), total, params)

    async def get_stats(
        self, *, actor: AuthenticatedPrincipal, assigned_to_id: int | None = None
    ) -> dict[str, int | None]:
        return await self._repo.get_stats(
            visible_to_user_id=self.visible_to(actor), assigned_to_id=assigned_to_id, tz=self._tz
        )

    async def _get_visible(self, followup_id: int, actor: AuthenticatedPrincipal) -> FollowUp:
        item = await self._repo.get_by_id(followup_id)
        uid = self.visible_to(actor)
        if item is None or (
            uid is not None and uid not in (item.assigned_to_id, item.created_by_id)
        ):
            raise FollowUpNotFoundError(f"Follow-up {followup_id} not found.")
        return item

    async def apply_action(
        self,
        *,
        followup_id: int,
        action: str,
        actor: AuthenticatedPrincipal,
        snooze_minutes: int = 60,
        due_at: datetime | None = None,
    ) -> FollowUp:
        item = await self._get_visible(followup_id, actor)
        now = datetime.now(UTC)
        if action == "done":
            if item.status != "pending":
                raise FollowUpTransitionError("Only pending follow-ups can be completed.")
            item.status = "done"
            item.completed_at = now
            await self._maybe_spawn_next_recurrence(item, now=now)
        elif action in ("cancel", "snooze") and item.status != "pending":
            raise FollowUpTransitionError("Only pending follow-ups can be cancelled or snoozed.")
        elif action == "cancel":
            item.status = "cancelled"
        elif action == "snooze":
            # Snooze counts from now (Django parity) so an overdue item actually leaves "overdue".
            item.due_at = (
                as_utc(due_at, self._tz) if due_at else now + timedelta(minutes=snooze_minutes)
            )
            item.notified_at = None
        else:
            raise FollowUpTransitionError(f"Unsupported follow-up action '{action}'.")

        await self._uow.commit()
        return item

    async def update_follow_up(
        self, followup_id: int, *, actor: AuthenticatedPrincipal, changes: dict[str, Any]
    ) -> FollowUp:
        """Edit a follow-up/to-do. Moving the due time re-arms its reminder."""
        item = await self._get_visible(followup_id, actor)
        nullable = ("due_at", "channel_id", "assigned_to_id")
        changes = {
            k: v
            for k, v in changes.items()
            if k in EDITABLE_FIELDS and (v is not None or k in nullable)
        }
        await self._validate_refs(
            channel_id=changes.get("channel_id"), assigned_to_id=changes.get("assigned_to_id")
        )
        if "due_at" in changes:
            changes["due_at"] = as_utc(changes["due_at"], self._tz)
            item.notified_at = None
        if "related_url" in changes:
            changes["related_url"] = safe_url(changes["related_url"])[:500]
        if "title" in changes:
            changes["title"] = changes["title"].strip()[:240]
            if not changes["title"]:
                raise FollowUpTransitionError("Title cannot be blank.")
        for name, value in changes.items():
            setattr(item, name, value)
        await self._uow.commit()
        return item

    async def delete_follow_up(
        self, followup_id: int, *, actor: AuthenticatedPrincipal
    ) -> FollowUp:
        item = await self._get_visible(followup_id, actor)
        await self._repo.delete(item)
        await self._uow.commit()
        return item

    async def _maybe_spawn_next_recurrence(self, completed: FollowUp, *, now: datetime) -> None:
        if not completed.recurrence:
            return
        next_due = next_occurrence(
            completed.due_at or now, completed.recurrence, now=now, tz=self._tz
        )
        if next_due is None:
            return
        await self.create_follow_up(
            title=completed.title,
            note=completed.note,
            kind=completed.kind,
            source=completed.source,
            priority=completed.priority,
            due_at=next_due,
            recurrence=completed.recurrence,
            remind_before_minutes=completed.remind_before_minutes,
            channel_id=completed.channel_id,
            assigned_to_id=completed.assigned_to_id,
            created_by_id=completed.created_by_id,
            related_label=completed.related_label,
            related_url=completed.related_url,
            entity_type=completed.entity_type,
            entity_id=completed.entity_id,
            commit=False,
            validate_refs=False,
        )
