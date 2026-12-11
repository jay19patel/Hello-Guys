"""Google Calendar + Google Meet async integration service implementing CalendarSyncPort."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from app.core.http_client import ExternalHttpClient
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService


@dataclass(frozen=True, slots=True)
class CalendarMeetingResult:
    """Result returned after pushing a calendar event + Google Meet to Google Calendar."""

    google_event_id: str
    google_event_url: str
    meet_url: str


@runtime_checkable
class CalendarSyncPort(Protocol):
    """Port exposed to CRM & AI tools so they never couple directly to Google REST details."""

    async def create_meeting_event(
        self,
        *,
        title: str,
        description: str,
        start_at: datetime,
        end_at: datetime,
        timezone_name: str,
        attendees: list[str],
        with_google_meet: bool = True,
    ) -> CalendarMeetingResult: ...


class GoogleCalendarService:
    """Async Google Calendar v3 service with automatic Google Meet link generation."""

    _BASE_URL = "https://www.googleapis.com/calendar/v3"

    def __init__(self, *, oauth: GoogleOAuthService, http: ExternalHttpClient) -> None:
        self._oauth = oauth
        self._http = http

    async def create_meeting_event(
        self,
        *,
        title: str,
        description: str,
        start_at: datetime,
        end_at: datetime,
        timezone_name: str = "Asia/Kolkata",
        attendees: list[str] | None = None,
        with_google_meet: bool = True,
    ) -> CalendarMeetingResult:
        """Create a Google Calendar event and optionally provision a Google Meet conference link."""
        token, acct = await self._oauth.get_access_token()
        calendar_id = acct.calendar_id or "primary"

        payload: dict[str, Any] = {
            "summary": title,
            "description": description,
            "start": {"dateTime": start_at.isoformat(), "timeZone": timezone_name},
            "end": {"dateTime": end_at.isoformat(), "timeZone": timezone_name},
        }
        if attendees:
            payload["attendees"] = [
                {"email": email.strip()} for email in attendees if email.strip()
            ]
        if with_google_meet:
            payload["conferenceData"] = {
                "createRequest": {
                    "requestId": uuid4().hex,
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }
            }

        # sendUpdates=all: Google emails the invite to attendees (as Django's sync_meeting did).
        params = {"sendUpdates": "all"}
        if with_google_meet:
            params["conferenceDataVersion"] = "1"
        resp = await self._http.request(
            "POST",
            f"{self._BASE_URL}/calendars/{calendar_id}/events",
            headers={"Authorization": f"Bearer {token}"},
            params=params,
            json=payload,
        )
        data = resp.json()
        meet_url = data.get("hangoutLink") or ""
        if not meet_url:
            entry_points = data.get("conferenceData", {}).get("entryPoints", [])
            for ep in entry_points:
                if ep.get("entryPointType") == "video" and ep.get("uri"):
                    meet_url = ep["uri"]
                    break

        return CalendarMeetingResult(
            google_event_id=data["id"],
            google_event_url=data.get("htmlLink", ""),
            meet_url=meet_url,
        )

    async def list_upcoming_events(self, *, max_results: int = 10) -> list[dict[str, Any]]:
        """List upcoming calendar events starting from now."""
        token, acct = await self._oauth.get_access_token()
        calendar_id = acct.calendar_id or "primary"
        resp = await self._http.request(
            "GET",
            f"{self._BASE_URL}/calendars/{calendar_id}/events",
            headers={"Authorization": f"Bearer {token}"},
            params={
                "timeMin": datetime.now(UTC).isoformat(),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": str(max_results),
            },
        )
        return list(resp.json().get("items", []))
