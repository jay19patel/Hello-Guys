"""Google Sheets v4 async service for spreadsheet creation, row appending, and reading."""

from typing import Any
from urllib.parse import quote

from app.core.http_client import ExternalHttpClient
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.google_workspace.models.google_account import GoogleFile
from app.modules.google_workspace.repositories.google_repository import GoogleFileRepository
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService


def _range(range_name: str) -> str:
    """Encode an A1 range for the URL path so '/', '?' or '#' cannot alter the request."""
    return quote(range_name, safe="!:'$")


class GoogleSheetsService:
    """Creates spreadsheets, appends structured rows, and reads cell ranges via Sheets v4."""

    _BASE_URL = "https://sheets.googleapis.com/v4/spreadsheets"

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        files: GoogleFileRepository,
        oauth: GoogleOAuthService,
        http: ExternalHttpClient,
    ) -> None:
        self._uow = uow
        self._files = files
        self._oauth = oauth
        self._http = http

    async def create_spreadsheet(
        self,
        *,
        title: str,
        sheet_names: list[str] | None = None,
        headers: list[str] | None = None,
        customer_id: int | None = None,
    ) -> GoogleFile:
        """Create a new Google Sheet, optionally initialize header row, and index in SQLite."""
        token, _ = await self._oauth.get_access_token()
        body: dict[str, Any] = {"properties": {"title": title}}
        if sheet_names:
            body["sheets"] = [{"properties": {"title": name}} for name in sheet_names]

        resp = await self._http.request(
            "POST",
            self._BASE_URL,
            headers={"Authorization": f"Bearer {token}"},
            json=body,
        )
        data = resp.json()
        spreadsheet_id = data["spreadsheetId"]
        spreadsheet_url = data.get(
            "spreadsheetUrl", f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}"
        )

        if headers:
            first_tab = sheet_names[0] if sheet_names else "Sheet1"
            await self.append_rows(
                spreadsheet_id=spreadsheet_id,
                range_name=f"{first_tab}!A1",
                rows=[headers],
            )

        record = GoogleFile(
            customer_id=customer_id,
            owner_user_id=self._oauth.owner_user_id,
            kind="spreadsheet",
            google_id=spreadsheet_id,
            name=title,
            url=spreadsheet_url,
            metadata_json={"sheets": sheet_names or ["Sheet1"]},
        )
        await self._files.add(record)
        await self._uow.commit()
        return record

    async def append_rows(
        self,
        *,
        spreadsheet_id: str,
        range_name: str,
        rows: list[list[Any]],
    ) -> dict[str, Any]:
        """Append rows to an existing Google Spreadsheet range."""
        token, _ = await self._oauth.get_access_token()
        resp = await self._http.request(
            "POST",
            f"{self._BASE_URL}/{quote(spreadsheet_id, safe='')}/values/{_range(range_name)}:append",
            headers={"Authorization": f"Bearer {token}"},
            params={"valueInputOption": "USER_ENTERED"},
            json={"values": rows},
        )
        return dict(resp.json())

    async def read_range(self, *, spreadsheet_id: str, range_name: str) -> list[list[Any]]:
        """Read cell values from a Google Spreadsheet range."""
        token, _ = await self._oauth.get_access_token()
        resp = await self._http.request(
            "GET",
            f"{self._BASE_URL}/{quote(spreadsheet_id, safe='')}/values/{_range(range_name)}",
            headers={"Authorization": f"Bearer {token}"},
        )
        return list(resp.json().get("values", []))
