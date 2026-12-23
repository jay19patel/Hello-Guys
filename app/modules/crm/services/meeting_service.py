"""CRM Meeting orchestration, Google Calendar/Meet sync port, and transcript parser."""

import re
from datetime import UTC, datetime

from app.core.base_service import BaseService
from app.core.exceptions import ValidationError
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.crm.exceptions import (
    CustomerNotFoundError,
    MeetingNotFoundError,
    MeetingTimeRangeError,
    OpportunityNotFoundError,
)
from app.modules.crm.models.crm_models import Activity, Meeting, MeetingTranscript
from app.modules.crm.repositories.crm_repository import (
    ActivityRepository,
    CustomerRepository,
    MeetingRepository,
    MeetingTranscriptRepository,
    OpportunityRepository,
)
from app.modules.google_workspace.services.calendar_service import CalendarSyncPort
from app.shared.constants import DEFAULT_TIMEZONE
from app.shared.schemas import Page, PageParams

_VTT_TIME_RE = re.compile(
    r"^(?P<start>\d{1,2}:?\d{2}:\d{2}(?:[.,]\d{1,3})?)\s*-->\s*(?P<end>\d{1,2}:?\d{2}:\d{2}(?:[.,]\d{1,3})?)"
)
_VTT_VOICE_TAG_RE = re.compile(r"^<v\s+([^>]+)>(.+?)(?:</v>)?$")
# "Note: ..." or "Action items: ..." are headings, not people.
_NON_SPEAKER_LABELS = frozenset(
    {
        "http",
        "https",
        "note",
        "notes",
        "action",
        "action items",
        "todo",
        "to do",
        "agenda",
        "summary",
        "decision",
        "decisions",
        "next steps",
        "re",
        "subject",
        "date",
        "time",
        "attendees",
        "follow up",
        "follow-up",
        "q",
        "a",
    }
)
_SPEAKER_LINE_RE = re.compile(
    r"^(?:\[(?P<ts>\d{1,2}:\d{2}(?::\d{2})?)\]\s*)?"
    r"(?P<speaker>[A-Za-z0-9_.@ \-]{1,50}):\s+(?P<text>.+)$"
)


class TranscriptParser:
    """Parses VTT, SRT, or `Speaker: text` transcripts into [{speaker, timestamp, text}].

    Ported 1:1 from Django crm.meetings.parse_transcript_text.
    """

    def parse(self, raw_text: str) -> list[dict[str, str]]:
        segments: list[dict[str, str]] = []
        current_ts = ""
        in_cue = False  # True once a segment was added for the current VTT cue
        for raw_line in (raw_text or "").splitlines():
            line = raw_line.strip()
            if not line:
                current_ts = ""
                in_cue = False
                continue
            if line == "WEBVTT" or line.isdigit():
                continue
            if match := _VTT_TIME_RE.match(line):
                current_ts = match.group("start").split(".")[0].split(",")[0].strip()
                in_cue = False
                continue
            if in_cue and segments:
                # Later lines of one cue continue the same speaker's text.
                segments[-1]["text"] = f"{segments[-1]['text']} {line}".strip()
                continue
            in_cue = bool(current_ts)
            if vmatch := _VTT_VOICE_TAG_RE.match(line):
                segments.append(
                    {
                        "speaker": vmatch.group(1).strip(),
                        "timestamp": current_ts,
                        "text": vmatch.group(2).strip(),
                    }
                )
                continue
            smatch = _SPEAKER_LINE_RE.match(line)
            if smatch and smatch.group("speaker").strip().lower() not in _NON_SPEAKER_LABELS:
                segments.append(
                    {
                        "speaker": smatch.group("speaker").strip(),
                        "timestamp": smatch.group("ts") or current_ts,
                        "text": smatch.group("text").strip(),
                    }
                )
                continue
            if segments and not current_ts:
                segments[-1]["text"] = f"{segments[-1]['text']} {line}".strip()
            else:
                segments.append({"speaker": "Speaker", "timestamp": current_ts, "text": line})
        return segments


class MeetingService(BaseService):
    """Schedules CRM meetings, provisions Google Meet links, and stores transcripts."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        meetings: MeetingRepository,
        transcripts: MeetingTranscriptRepository,
        activities: ActivityRepository,
        customers: CustomerRepository,
        opportunities: OpportunityRepository,
        calendar_port: CalendarSyncPort | None = None,
        parser: TranscriptParser | None = None,
    ) -> None:
        self._uow = uow
        self._meetings = meetings
        self._transcripts = transcripts
        self._activities = activities
        self._customers = customers
        self._opps = opportunities
        self._calendar = calendar_port
        self._parser = parser or TranscriptParser()

    async def schedule_meeting(
        self,
        *,
        title: str,
        start_at: datetime,
        end_at: datetime,
        description: str = "",
        customer_id: int | None = None,
        opportunity_id: int | None = None,
        timezone_name: str = DEFAULT_TIMEZONE,
        location: str = "",
        attendees: list[str] | None = None,
        organizer_id: int | None = None,
        sync_to_google: bool = True,
        with_google_meet: bool = True,
        project_id: int | None = None,
        task_id: int | None = None,
    ) -> Meeting:
        if end_at <= start_at:
            raise MeetingTimeRangeError("Meeting end_at must be strictly after start_at.")
        if customer_id is not None and await self._customers.get_by_id(customer_id) is None:
            raise CustomerNotFoundError(f"Customer {customer_id} not found.")
        if opportunity_id is not None:
            opp = await self._opps.get_by_id(opportunity_id)
            if opp is None:
                raise OpportunityNotFoundError(f"Opportunity {opportunity_id} not found.")
            if customer_id is not None and opp.customer_id != customer_id:
                raise ValidationError(
                    "Pick an opportunity of this customer.",
                    code="crm.opportunity_customer_mismatch",
                )
            customer_id = opp.customer_id  # so it also shows on the customer's page

        meeting = Meeting(
            title=title.strip(),
            description=description,
            customer_id=customer_id,
            opportunity_id=opportunity_id,
            start_at=start_at,
            end_at=end_at,
            timezone=timezone_name,
            location=location,
            attendees_json=attendees or [],
            organizer_id=organizer_id,
            project_id=project_id,
            task_id=task_id,
            status="scheduled",
        )
        await self._meetings.add(meeting)

        if sync_to_google and self._calendar is not None:
            # Save first: a failed DB write after Google succeeds would leave an orphan event.
            await self._uow.commit()
            await self._push(meeting, with_google_meet=with_google_meet)

        if customer_id is not None:
            await self._activities.add(
                Activity(
                    customer_id=customer_id,
                    opportunity_id=opportunity_id,
                    kind="meeting",
                    # The whole team reads this feed; project meetings are only for the project.
                    body="Project meeting scheduled."
                    if meeting.project_id
                    else f"Meeting scheduled: '{meeting.title}'"
                    + (f" ({meeting.meet_url})" if meeting.meet_url else ""),
                    created_by_id=organizer_id,
                )
            )
        await self._uow.commit()
        return meeting

    async def _push(self, meeting: Meeting, *, with_google_meet: bool) -> None:
        """Create the Google event; a failure is kept on the meeting instead of raised."""
        assert self._calendar is not None  # noqa: S101 - callers check
        try:
            synced = await self._calendar.create_meeting_event(
                title=meeting.title,
                description=meeting.description,
                start_at=meeting.start_at,
                end_at=meeting.end_at,
                timezone_name=meeting.timezone,
                attendees=list(meeting.attendees_json),
                with_google_meet=with_google_meet,
            )
            meeting.google_event_id = synced.google_event_id
            meeting.google_event_url = synced.google_event_url
            meeting.meet_url = synced.meet_url
            meeting.last_synced_at = datetime.now(UTC)
            meeting.sync_error = ""
        except Exception as exc:
            meeting.sync_error = str(exc)

    async def retry_google(self, meeting_id: int, *, actor_id: int) -> Meeting:
        """Put a meeting that never reached Google on the actor's calendar."""
        meeting = await self.get_meeting(meeting_id)
        if self._calendar is not None and not meeting.google_event_id:
            meeting.organizer_id = actor_id
            await self._push(meeting, with_google_meet=True)
            await self._uow.commit()
        return meeting

    async def get_meeting(self, meeting_id: int) -> Meeting:
        meeting = await self._meetings.get_by_id(meeting_id)
        if meeting is None:
            raise MeetingNotFoundError(f"Meeting {meeting_id} not found.")
        return meeting

    async def list_meetings(
        self,
        *,
        customer_id: int | None = None,
        status: str | None = None,
        upcoming: bool = False,
        params: PageParams,
    ) -> Page[Meeting]:
        items, total = await self._meetings.list_upcoming_or_all(
            customer_id=customer_id,
            status=status,
            upcoming_after=datetime.now(UTC) if upcoming else None,
            offset=params.offset,
            limit=params.page_size,
        )
        return self.paginate(list(items), total, params)

    async def add_transcript(
        self,
        *,
        meeting_id: int,
        raw_text: str,
        source: str = "manual",
        summary: str = "",
        language: str = "en",
    ) -> MeetingTranscript:
        meeting = await self.get_meeting(meeting_id)
        raw_text = raw_text.strip()
        if not raw_text:
            raise ValidationError("Transcript text cannot be empty.", code="crm.empty_transcript")
        segments = self._parser.parse(raw_text)
        transcript = MeetingTranscript(
            meeting_id=meeting_id,
            source=source,
            raw_text=raw_text,
            segments_json=segments,
            summary=summary,
            language=language,
        )
        await self._transcripts.add(transcript)
        if meeting.customer_id is not None:
            await self._activities.add(
                Activity(
                    customer_id=meeting.customer_id,
                    opportunity_id=meeting.opportunity_id,
                    kind="meeting",
                    body="Project meeting transcript saved."
                    if meeting.project_id
                    else f'Transcript saved for "{meeting.title}" ({len(raw_text.split())} words).',
                )
            )
        await self._uow.commit()
        return transcript
