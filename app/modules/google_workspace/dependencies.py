"""FastAPI Depends() wiring for google_workspace."""

from typing import Annotated

from fastapi import Depends

from app.core.dependencies import CacheDep, CipherDep, HttpClientDep, UnitOfWorkDep
from app.modules.google_workspace.repositories.google_repository import (
    GoogleAccountRepository,
    GoogleFileRepository,
)
from app.modules.google_workspace.services.calendar_service import GoogleCalendarService
from app.modules.google_workspace.services.drive_service import GoogleDriveService
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService
from app.modules.google_workspace.services.sheets_service import GoogleSheetsService


def get_google_oauth_service(
    uow: UnitOfWorkDep,
    cipher: CipherDep,
    cache: CacheDep,
    http: HttpClientDep,
) -> GoogleOAuthService:
    return GoogleOAuthService(
        uow=uow,
        repo=GoogleAccountRepository(uow.session),
        cipher=cipher,
        cache=cache,
        http=http,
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
GoogleCalendarDep = Annotated[GoogleCalendarService, Depends(get_google_calendar_service)]
GoogleSheetsDep = Annotated[GoogleSheetsService, Depends(get_google_sheets_service)]
GoogleDriveDep = Annotated[GoogleDriveService, Depends(get_google_drive_service)]
