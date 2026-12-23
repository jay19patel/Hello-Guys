"""REST router for Google Workspace OAuth, Calendar+Meet, Sheets, and Drive."""

from typing import Any

from fastapi import APIRouter, status

from app.modules.auth_identity.dependencies import AdminPrincipalDep, StaffPrincipalDep
from app.modules.google_workspace.api.schemas import (
    CalendarEventCreate,
    CalendarEventCreatedRead,
    DriveDocCreateRequest,
    DriveShareRequest,
    GoogleAuthUrlRead,
    GoogleConnectionTestRead,
    GoogleCredentialsConfigure,
    GoogleFileRead,
    GoogleStatusRead,
    SheetAppendRequest,
    SheetCreateRequest,
)
from app.modules.google_workspace.dependencies import (
    BusinessGoogleOAuthDep,
    GoogleCalendarDep,
    GoogleDriveDep,
    GoogleSheetsDep,
)
from app.shared.schemas import AckResponse

router = APIRouter(prefix="/google", tags=["Google Workspace"])


@router.get("/status", response_model=GoogleStatusRead, summary="Google Workspace status")
async def google_status(
    _staff: StaffPrincipalDep, oauth: BusinessGoogleOAuthDep
) -> GoogleStatusRead:
    acct = await oauth.get_status()
    return GoogleStatusRead(
        is_connected=bool(acct.refresh_token_encrypted),
        email=acct.email,
        calendar_id=acct.calendar_id,
        root_folder_id=acct.root_folder_id,
        scopes=list(acct.scopes_json),
        connected_at=acct.connected_at,
        last_error=acct.last_error,
    )


@router.put("/config", response_model=GoogleStatusRead, summary="Configure Google OAuth (Admin)")
async def configure_google(
    payload: GoogleCredentialsConfigure,
    _admin: AdminPrincipalDep,
    oauth: BusinessGoogleOAuthDep,
) -> GoogleStatusRead:
    acct = await oauth.configure_credentials(
        client_id=payload.client_id,
        client_secret=payload.client_secret,
        calendar_id=payload.calendar_id,
        root_folder_id=payload.root_folder_id,
        refresh_token=payload.refresh_token,
        email=payload.email,
    )
    return GoogleStatusRead(
        is_connected=bool(acct.refresh_token_encrypted),
        email=acct.email,
        calendar_id=acct.calendar_id,
        root_folder_id=acct.root_folder_id,
        scopes=list(acct.scopes_json),
        connected_at=acct.connected_at,
        last_error=acct.last_error,
    )


@router.get("/auth-url", response_model=GoogleAuthUrlRead, summary="Start Google OAuth2 PKCE")
async def get_auth_url(
    redirect_uri: str, _admin: AdminPrincipalDep, oauth: BusinessGoogleOAuthDep
) -> GoogleAuthUrlRead:
    auth_url, _ = await oauth.build_auth_url(redirect_uri=redirect_uri)
    return GoogleAuthUrlRead(auth_url=auth_url)


@router.post("/callback", response_model=GoogleStatusRead, summary="Complete Google OAuth callback")
async def oauth_callback(
    code: str, state: str, _admin: AdminPrincipalDep, oauth: BusinessGoogleOAuthDep
) -> GoogleStatusRead:
    acct = await oauth.handle_callback(code=code, state=state)
    return GoogleStatusRead(
        is_connected=bool(acct.refresh_token_encrypted),
        email=acct.email,
        calendar_id=acct.calendar_id,
        root_folder_id=acct.root_folder_id,
        scopes=list(acct.scopes_json),
        connected_at=acct.connected_at,
        last_error=acct.last_error,
    )


@router.post("/disconnect", response_model=AckResponse, summary="Disconnect Google Workspace")
async def disconnect_google(
    _admin: AdminPrincipalDep, oauth: BusinessGoogleOAuthDep
) -> AckResponse:
    await oauth.disconnect()
    return AckResponse(message="Google Workspace disconnected.")


@router.post(
    "/test",
    response_model=GoogleConnectionTestRead,
    summary="Test live Google Workspace OAuth & Calendar connection (Admin)",
)
async def test_google_connection(
    _admin: AdminPrincipalDep, oauth: BusinessGoogleOAuthDep
) -> GoogleConnectionTestRead:
    res = await oauth.test_connection()
    return GoogleConnectionTestRead(**res)


@router.post(
    "/calendar/events",
    response_model=CalendarEventCreatedRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create Google Calendar event (with optional Google Meet link)",
)
async def create_calendar_event(
    payload: CalendarEventCreate,
    _staff: StaffPrincipalDep,
    calendar: GoogleCalendarDep,
) -> CalendarEventCreatedRead:
    res = await calendar.create_meeting_event(
        title=payload.title,
        description=payload.description,
        start_at=payload.start_at,
        end_at=payload.end_at,
        timezone_name=payload.timezone_name,
        attendees=payload.attendees,
        with_google_meet=payload.with_google_meet,
    )
    return CalendarEventCreatedRead(
        google_event_id=res.google_event_id,
        google_event_url=res.google_event_url,
        meet_url=res.meet_url,
    )


@router.get("/calendar/events", summary="List upcoming Google Calendar events")
async def list_calendar_events(
    _staff: StaffPrincipalDep, calendar: GoogleCalendarDep, max_results: int = 10
) -> list[dict[str, Any]]:
    return await calendar.list_upcoming_events(max_results=max_results)


@router.post(
    "/sheets",
    response_model=GoogleFileRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create Google Spreadsheet",
)
async def create_spreadsheet(
    payload: SheetCreateRequest,
    _staff: StaffPrincipalDep,
    sheets: GoogleSheetsDep,
) -> GoogleFileRead:
    created = await sheets.create_spreadsheet(
        title=payload.title,
        sheet_names=payload.sheet_names,
        headers=payload.headers or None,
        customer_id=payload.customer_id,
    )
    return GoogleFileRead.model_validate(created)


@router.post("/sheets/{spreadsheet_id}/append", summary="Append rows to Google Sheet")
async def append_sheet_rows(
    spreadsheet_id: str,
    payload: SheetAppendRequest,
    _staff: StaffPrincipalDep,
    sheets: GoogleSheetsDep,
) -> dict[str, Any]:
    return await sheets.append_rows(
        spreadsheet_id=spreadsheet_id,
        range_name=payload.range_name,
        rows=payload.rows,
    )


@router.get("/sheets/{spreadsheet_id}/values", summary="Read values from Google Sheet")
async def read_sheet_values(
    spreadsheet_id: str,
    _staff: StaffPrincipalDep,
    sheets: GoogleSheetsDep,
    range_name: str = "Sheet1!A1:Z100",
) -> dict[str, Any]:
    values = await sheets.read_range(spreadsheet_id=spreadsheet_id, range_name=range_name)
    return {"spreadsheet_id": spreadsheet_id, "range": range_name, "values": values}


@router.get("/files", response_model=list[GoogleFileRead], summary="List indexed Google files")
async def list_files(
    _staff: StaffPrincipalDep,
    drive: GoogleDriveDep,
    customer_id: int | None = None,
    kind: str | None = None,
) -> list[GoogleFileRead]:
    items = await drive.list_indexed_files(customer_id=customer_id, kind=kind)
    return [GoogleFileRead.model_validate(f) for f in items]


@router.post(
    "/files/doc",
    response_model=GoogleFileRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create Google Doc",
)
async def create_doc(
    payload: DriveDocCreateRequest,
    _staff: StaffPrincipalDep,
    drive: GoogleDriveDep,
) -> GoogleFileRead:
    doc = await drive.create_document(
        name=payload.name,
        customer_id=payload.customer_id,
        parent_folder_id=payload.parent_folder_id,
    )
    return GoogleFileRead.model_validate(doc)


@router.post("/files/{google_id}/share", summary="Share Google Drive file or Sheet")
async def share_file(
    google_id: str,
    payload: DriveShareRequest,
    _staff: StaffPrincipalDep,
    drive: GoogleDriveDep,
) -> dict[str, Any]:
    return await drive.share_file(google_id=google_id, email=payload.email, role=payload.role)
