"""FastAPI Depends() wiring for google_workspace."""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request

from app.core.dependencies import (
    CacheDep,
    CipherDep,
    HttpClientDep,
    SettingsDep,
    UnitOfWorkDep,
)
from app.core.email import EmailSenderPort
from app.modules.google_workspace.repositories.google_repository import (
    GoogleAccountRepository,
    GoogleFileRepository,
)
from app.modules.google_workspace.services.calendar_service import GoogleCalendarService
from app.modules.google_workspace.services.drive_service import GoogleDriveService
from app.modules.google_workspace.services.gmail_service import GmailService
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService
from app.modules.google_workspace.services.sheets_service import GoogleSheetsService


def get_google_oauth_service(
    request: Request,
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    cache: CacheDep,
    http: HttpClientDep,
    settings: SettingsDep,
) -> GoogleOAuthService:
    """The signed-in person's Google account; the business one on public/bot requests."""
    return GoogleOAuthService(
        uow=uow,
        repo=GoogleAccountRepository(uow.session),
        cipher=cipher,
        cache=cache,
        http=http,
        settings=settings,
        # Set by get_current_principal once the session is verified.
        current_user_id=lambda: getattr(request.state, "user_id", None),
    )


def get_business_google_oauth_service(
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    cache: CacheDep,
    http: HttpClientDep,
    settings: SettingsDep,
) -> GoogleOAuthService:
    """The shared business account, whoever is signed in (Admin settings)."""
    return GoogleOAuthService(
        uow=uow,
        repo=GoogleAccountRepository(uow.session),
        cipher=cipher,
        cache=cache,
        http=http,
        settings=settings,
    )


def get_google_calendar_service(
    oauth: Annotated[GoogleOAuthService, Depends(get_google_oauth_service)],
    http: HttpClientDep,
) -> GoogleCalendarService:
    return GoogleCalendarService(oauth=oauth, http=http)


def get_google_sheets_service(
    uow: UnitOfWorkDep,
    oauth: Annotated[GoogleOAuthService, Depends(get_google_oauth_service)],
    http: HttpClientDep,
) -> GoogleSheetsService:
    return GoogleSheetsService(
        uow=uow,
        files=GoogleFileRepository(uow.session),
        oauth=oauth,
        http=http,
    )


def get_google_drive_service(
    uow: UnitOfWorkDep,
    oauth: Annotated[GoogleOAuthService, Depends(get_google_oauth_service)],
    http: HttpClientDep,
) -> GoogleDriveService:
    return GoogleDriveService(
        uow=uow,
        files=GoogleFileRepository(uow.session),
        oauth=oauth,
        http=http,
    )


GoogleOAuthDep = Annotated[GoogleOAuthService, Depends(get_google_oauth_service)]
BusinessGoogleOAuthDep = Annotated[
    GoogleOAuthService, Depends(get_business_google_oauth_service)
]
GoogleCalendarDep = Annotated[GoogleCalendarService, Depends(get_google_calendar_service)]
GoogleSheetsDep = Annotated[GoogleSheetsService, Depends(get_google_sheets_service)]
GoogleDriveDep = Annotated[GoogleDriveService, Depends(get_google_drive_service)]


def get_gmail_service(
    oauth: Annotated[GoogleOAuthService, Depends(get_google_oauth_service)],
    http: HttpClientDep,
) -> GmailService:
    return GmailService(oauth=oauth, http=http)


def get_email_sender(
    gmail: Annotated[GmailService, Depends(get_gmail_service)],
) -> EmailSenderPort:
    """The app-wide mail sender. Swap the provider here; callers only see the port."""
    return gmail


GmailDep = Annotated[GmailService, Depends(get_gmail_service)]
EmailSenderDep = Annotated[EmailSenderPort, Depends(get_email_sender)]


def get_drive_for_user(
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    cache: CacheDep,
    http: HttpClientDep,
    settings: SettingsDep,
) -> Callable[[int], GoogleDriveService]:
    """Drive of a given person: a file's owner is not always the one who clicks it."""

    def build(user_id: int) -> GoogleDriveService:
        oauth = GoogleOAuthService(
            uow=uow,
            repo=GoogleAccountRepository(uow.session),
            cipher=cipher,
            cache=cache,
            http=http,
            settings=settings,
            current_user_id=lambda: user_id,
        )
        return GoogleDriveService(
            uow=uow, files=GoogleFileRepository(uow.session), oauth=oauth, http=http
        )

    return build


DriveForUserDep = Annotated[Callable[[int], GoogleDriveService], Depends(get_drive_for_user)]
