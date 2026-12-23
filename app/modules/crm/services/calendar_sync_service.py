"""Google Calendar -> app: each person's agenda, and customer meetings linked to the CRM."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import structlog
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert

from app.core.base_service import BaseService
from app.core.cache import CachePort, safe_bump_namespace_version
from app.core.exceptions import AppError
from app.core.http_client import ExternalHttpClient
from app.core.permissions import UserRole
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.models.user import User
from app.modules.crm.exceptions import MeetingNotFoundError
from app.modules.crm.models.crm_models import (
    Customer,
    Meeting,
    MeetingRecording,
    MeetingTranscript,
    Opportunity,
)
from app.modules.google_workspace.models import (
    GoogleCalendarEvent,
    GoogleCalendarSync,
    GoogleUserAccount,
)
from app.modules.google_workspace.repositories.google_repository import GoogleAccountRepository
from app.modules.google_workspace.services.calendar_service import (
    GoogleCalendarService,
    meeting_link,
)
from app.modules.google_workspace.services.oauth_service import (
    CALENDAR_SCOPE,
    GoogleOAuthService,
)
from app.modules.pms.models.pms_models import Project, ProjectMember, Task
from app.modules.workspace_ops.services.followup_service import local_tz
from app.shared.constants import CALENDAR_SYNC_MINUTES

logger = structlog.get_logger(__name__)

PAST_DAYS, FUTURE_DAYS = 30, 90
# A sync that crashed half-way must not block the next one for ever.
STUCK_AFTER = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class AgendaItem:
    """One row on the Meetings page: a CRM meeting, or a private calendar event."""

    title: str
    start_at: datetime
    end_at: datetime
    status: str = "scheduled"
    all_day: bool = False
    location: str = ""
    meet_url: str = ""
    event_url: str = ""
    meeting_id: int | None = None  # None = private calendar event
    customer_id: int | None = None
    customer_name: str = ""
    on_google: bool = True
    sync_error: str = ""
    deal_id: int | None = None
    deal_title: str = ""
    project_id: int | None = None
    project_name: str = ""
    task_id: int | None = None
    task_title: str = ""
    recordings: int = 0
    has_transcript: bool = False


@dataclass(frozen=True, slots=True)
class SyncStatus:
    synced_at: datetime | None
    next_at: datetime
    error: str
    stalled: bool  # the background worker missed several rounds


@dataclass(frozen=True, slots=True)
class _Event:
    google_id: str
    title: str
    start_at: datetime
    end_at: datetime
    all_day: bool
    location: str
    event_url: str
    meet_url: str
    guests: tuple[str, ...]
    private: bool


def _parse_event(raw: dict[str, Any]) -> _Event | None:
    """None for events that do not belong on an agenda (cancelled, declined, malformed)."""
    if raw.get("status") == "cancelled":
        return None
    people = raw.get("attendees", [])
    if any(p.get("self") and p.get("responseStatus") == "declined" for p in people):
        return None
    start, end = raw.get("start", {}), raw.get("end", {})
    try:
        all_day = "date" in start
        if all_day:
            tz = local_tz()
            start_at = datetime.combine(date.fromisoformat(start["date"]), time(), tz)
            end_at = datetime.combine(date.fromisoformat(end["date"]), time(), tz)
        else:
            start_at = datetime.fromisoformat(start["dateTime"])
            end_at = datetime.fromisoformat(end["dateTime"])
    except (KeyError, ValueError):
        return None
    organizer = raw.get("organizer", {})
    emails = [p.get("email", "") for p in [*people, organizer] if not p.get("resource")]
    return _Event(
        google_id=str(raw["id"]),
        title=str(raw.get("summary") or "(no title)")[:200],
        start_at=start_at.astimezone(UTC),
        end_at=end_at.astimezone(UTC),
        all_day=all_day,
        location=str(raw.get("location") or "")[:255],
        event_url=str(raw.get("htmlLink") or ""),
        meet_url=meeting_link(raw),
        guests=tuple(dict.fromkeys(e.strip().lower() for e in emails if e)),
        private=raw.get("visibility") in ("private", "confidential"),
    )


class CalendarSyncService(BaseService):
    """Keeps a local copy of each person's calendar and links customer meetings.

    Only meetings with a customer's email reach the shared CRM. Everything else, and any event
    marked private in Google, stays visible to its owner alone.
    """

    def __init__(
        self, *, uow: SQLAlchemyUnitOfWork, calendar: GoogleCalendarService, cache: CachePort
    ) -> None:
        self._uow = uow
        self._calendar = calendar
        self._cache = cache

    @classmethod
    async def sync_everyone(
        cls,
        *,
        uow: SQLAlchemyUnitOfWork,
        cipher: CipherService,
        cache: CachePort,
        http: ExternalHttpClient,
    ) -> str:
        """Worker entry point: one person's failure never stops the others."""
        rows = (
            await uow.session.execute(
                select(User.id)
                .join(GoogleUserAccount, GoogleUserAccount.user_id == User.id)
                .where(User.is_active.is_(True), GoogleUserAccount.refresh_token_encrypted != "")
            )
        ).scalars()
        ok = failed = 0
        for user_id in list(rows):
            oauth = GoogleOAuthService(
                uow=uow,
                repo=GoogleAccountRepository(uow.session),
                cipher=cipher,
                cache=cache,
                http=http,
                current_user_id=lambda uid=user_id: uid,  # type: ignore[misc]
            )
            service = cls(
                uow=uow, calendar=GoogleCalendarService(oauth=oauth, http=http), cache=cache
            )
            error = await service.sync_user(user_id)
            ok, failed = (ok, failed + 1) if error else (ok + 1, failed)
        return f"Synced {ok} calendar(s), {failed} failed."

    async def sync_user(self, user_id: int) -> str:
        """Refresh one person's calendar; returns the error text ("" on success)."""
        session = self._uow.session
        now = datetime.now(UTC)
        await session.execute(
            insert(GoogleCalendarSync).values(user_id=user_id, error="").on_conflict_do_nothing()
        )
        claimed = await session.execute(
            update(GoogleCalendarSync)
            .where(
                GoogleCalendarSync.user_id == user_id,
                or_(
                    GoogleCalendarSync.started_at.is_(None),
                    GoogleCalendarSync.started_at < now - STUCK_AFTER,
                ),
            )
            .values(started_at=now)
        )
        await self._uow.commit()
        if not claimed.rowcount:  # type: ignore[attr-defined]
            return ""  # already running elsewhere

        error, raw_events = "", []
        try:
            acct = await session.get(GoogleUserAccount, user_id)
            if acct is None or CALENDAR_SCOPE not in (acct.scopes_json or []):
                error = "Calendar permission is missing. Reconnect Google and keep it ticked."
            else:
                raw_events = await self._calendar.list_window(
                    start=now - timedelta(days=PAST_DAYS), end=now + timedelta(days=FUTURE_DAYS)
                )
        except AppError as exc:
            error = exc.message
        except Exception:
            logger.exception("calendar_sync_failed", user_id=user_id)
            error = "Could not reach Google Calendar. It will be tried again."
        # End the read snapshot; the next statement is a write, so SQLite then holds the write
        # lock and two syncs cannot both import the same event.
        await self._uow.commit()

        done: dict[str, Any] = {"started_at": None, "error": error}
        if not error:
            done["synced_at"] = datetime.now(UTC)
        try:
            await session.execute(
                update(GoogleCalendarSync)
                .where(GoogleCalendarSync.user_id == user_id)
                .values(**done)
            )
            if not error:
                await self._store(user_id, raw_events)
            await self._uow.commit()
        except Exception:
            await session.rollback()
            logger.exception("calendar_store_failed", user_id=user_id)
            error = "The calendar could not be saved. It will be tried again."
            await session.execute(
                update(GoogleCalendarSync)
                .where(GoogleCalendarSync.user_id == user_id)
                .values(started_at=None, error=error)
            )
            await self._uow.commit()
        if not error:
            await safe_bump_namespace_version(self._cache, "crm", "portal")
        return error

    async def _store(self, user_id: int, raw_events: list[dict[str, Any]]) -> None:
        session = self._uow.session
        events = [e for raw in raw_events if (e := _parse_event(raw)) is not None]
        await session.execute(
            delete(GoogleCalendarEvent).where(GoogleCalendarEvent.user_id == user_id)
        )
        session.add_all(
            GoogleCalendarEvent(
                user_id=user_id,
                google_event_id=e.google_id,
                title=e.title,
                start_at=e.start_at,
                end_at=e.end_at,
                all_day=e.all_day,
                location=e.location,
                event_url=e.event_url,
                meet_url=e.meet_url,
            )
            for e in events
        )

        cancelled = [str(r["id"]) for r in raw_events if r.get("status") == "cancelled"]
        ids = [e.google_id for e in events] + cancelled
        meetings = {
            m.google_event_id: m
            for m in (
                await session.execute(select(Meeting).where(Meeting.google_event_id.in_(ids)))
            ).scalars()
        }
        # Only the person who owns the meeting here may change it for the team.
        for google_id in cancelled:
            m = meetings.get(google_id)
            if m is not None and m.organizer_id == user_id:
                m.status = "cancelled"

        user = await session.get(User, user_id)
        is_staff = user is not None and user.role in (UserRole.ADMIN, UserRole.AGENT)
        customers = await self._customers_by_email({g for e in events for g in e.guests})
        for e in events:
            customer_id = next((customers[g] for g in e.guests if g in customers), None)
            m = meetings.get(e.google_id)
            if m is None:
                if not is_staff or customer_id is None or e.private or e.end_at <= e.start_at:
                    continue
                m = Meeting(google_event_id=e.google_id, organizer_id=user_id)
                session.add(m)
            elif m.organizer_id != user_id:
                continue
            m.title, m.start_at, m.end_at = e.title, e.start_at, e.end_at
            m.location, m.meet_url, m.google_event_url = e.location, e.meet_url, e.event_url[:500]
            m.attendees_json = list(e.guests)
            m.customer_id = m.customer_id or customer_id
            m.status = "scheduled"
            m.sync_error = ""
            m.last_synced_at = datetime.now(UTC)

    async def _customers_by_email(self, emails: set[str]) -> dict[str, int]:
        """Customer id per email, leaving out our own team."""
        session = self._uow.session
        team = set((await session.execute(select(func.lower(User.email)))).scalars())
        wanted = emails - team
        rows = await session.execute(
            select(func.lower(Customer.email), func.min(Customer.id))
            .where(func.lower(Customer.email).in_(wanted))
            .group_by(func.lower(Customer.email))
        )
        return {email: cid for email, cid in rows.all()}

    async def status(self, user_id: int, *, sync_if_new: bool = False) -> SyncStatus:
        """Sync state; `sync_if_new` runs the very first sync now instead of awaiting the worker."""
        session = self._uow.session
        row = await session.get(GoogleCalendarSync, user_id, populate_existing=True)
        if sync_if_new and (row is None or (row.synced_at is None and not row.error)):
            await self.sync_user(user_id)
            row = await session.get(GoogleCalendarSync, user_id, populate_existing=True)
        now = datetime.now(UTC)
        step = CALENDAR_SYNC_MINUTES * 60
        next_at = datetime.fromtimestamp((int(now.timestamp()) // step + 1) * step, UTC)
        synced_at = row.synced_at if row else None
        if synced_at is not None and synced_at.tzinfo is None:
            synced_at = synced_at.replace(tzinfo=UTC)
        error = row.error if row else ""
        late = synced_at is not None and now - synced_at > timedelta(seconds=step * 2.5)
        return SyncStatus(
            synced_at=synced_at, next_at=next_at, error=error, stalled=late and not error
        )

    async def agenda(
        self, user_id: int, *, past: bool = False, private: bool = True, limit: int = 100
    ) -> list[AgendaItem]:
        """Team CRM meetings plus (when `private`) this person's own other events."""
        session = self._uow.session
        now = datetime.now(UTC)
        stmt = await self._visible_meetings(user_id)
        items = await self._items(
            stmt.where(Meeting.end_at < now).order_by(Meeting.start_at.desc()).limit(limit)
            if past
            else stmt.where(Meeting.end_at >= now, Meeting.status == "scheduled")
            .order_by(Meeting.start_at)
            .limit(limit)
        )
        if private:
            ev = GoogleCalendarEvent
            linked = select(Meeting.google_event_id).where(Meeting.google_event_id != "")
            own = select(ev).where(ev.user_id == user_id, ev.google_event_id.not_in(linked))
            own = (
                own.where(ev.end_at < now).order_by(ev.start_at.desc())
                if past
                else own.where(ev.end_at >= now).order_by(ev.start_at)
            )
            items += [
                AgendaItem(
                    title=e.title,
                    start_at=e.start_at,
                    end_at=e.end_at,
                    all_day=e.all_day,
                    location=e.location,
                    meet_url=e.meet_url,
                    event_url=e.event_url,
                )
                for e in (await session.execute(own.limit(limit))).scalars()
            ]
        return sorted(items, key=lambda i: i.start_at, reverse=past)[:limit]

    async def linked(
        self,
        user_id: int,
        *,
        customer_id: int | None = None,
        deal_id: int | None = None,
        project_id: int | None = None,
        task_id: int | None = None,
    ) -> list[AgendaItem]:
        """Meetings about one customer, deal, project or task, newest first."""
        stmt = await self._visible_meetings(user_id)
        for column, value in (
            (Meeting.customer_id, customer_id),
            (Meeting.opportunity_id, deal_id),
            (Meeting.project_id, project_id),
            (Meeting.task_id, task_id),
        ):
            if value is not None:
                stmt = stmt.where(column == value)
        return await self._items(stmt.order_by(Meeting.start_at.desc()).limit(200))

    async def get_visible(self, meeting_id: int, user_id: int) -> tuple[Meeting, AgendaItem]:
        """One meeting, or "not found" when it belongs to a project this person is not on."""
        items = await self._items(
            (await self._visible_meetings(user_id)).where(Meeting.id == meeting_id)
        )
        meeting = await self._uow.session.get(Meeting, meeting_id)
        if not items or meeting is None:
            raise MeetingNotFoundError(f"Meeting {meeting_id} not found.")
        return meeting, items[0]

    async def transcripts(self, meeting_id: int) -> list[MeetingTranscript]:
        stmt = (
            select(MeetingTranscript)
            .where(MeetingTranscript.meeting_id == meeting_id)
            .order_by(MeetingTranscript.id.desc())
        )
        return list((await self._uow.session.execute(stmt)).scalars())

    async def _visible_meetings(self, user_id: int) -> Any:
        """Base query. Meetings of a project are limited to the people on that project."""
        stmt = (
            select(Meeting, Customer.name, Opportunity.title, Project.name, Task.title)
            .outerjoin(Customer, Customer.id == Meeting.customer_id)
            .outerjoin(Opportunity, Opportunity.id == Meeting.opportunity_id)
            .outerjoin(Project, Project.id == Meeting.project_id)
            .outerjoin(Task, Task.id == Meeting.task_id)
        )
        user = await self._uow.session.get(User, user_id)
        if user is not None and user.role == UserRole.ADMIN:
            return stmt
        mine = select(ProjectMember.project_id).where(ProjectMember.user_id == user_id)
        return stmt.where(
            or_(
                Meeting.project_id.is_(None),
                Meeting.organizer_id == user_id,
                Project.owner_id == user_id,
                Meeting.project_id.in_(mine),
            )
        )

    async def _items(self, stmt: Any) -> list[AgendaItem]:
        session = self._uow.session
        rows = (await session.execute(stmt)).all()
        ids = [row[0].id for row in rows]
        audio: dict[int, int] = {
            mid: n
            for mid, n in await session.execute(
                select(MeetingRecording.meeting_id, func.count())
                .where(MeetingRecording.meeting_id.in_(ids))
                .group_by(MeetingRecording.meeting_id)
            )
        }
        written = set(
            (
                await session.execute(
                    select(MeetingTranscript.meeting_id).where(
                        MeetingTranscript.meeting_id.in_(ids)
                    )
                )
            ).scalars()
        )
        return [
            AgendaItem(
                title=m.title,
                start_at=m.start_at,
                end_at=m.end_at,
                status=m.status,
                location=m.location,
                meet_url=m.meet_url,
                event_url=m.google_event_url,
                meeting_id=m.id,
                customer_id=m.customer_id,
                customer_name=customer or "",
                on_google=bool(m.google_event_id),
                sync_error=m.sync_error,
                deal_id=m.opportunity_id,
                deal_title=deal or "",
                project_id=m.project_id,
                project_name=project or "",
                task_id=m.task_id,
                task_title=task or "",
                recordings=audio.get(m.id, 0),
                has_transcript=m.id in written,
            )
            for m, customer, deal, project, task in rows
        ]
