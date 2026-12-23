"""Google Drive v3 async service for customer folders, docs, and sharing."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.exceptions import ValidationError
from app.core.http_client import ExternalHttpClient
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.google_workspace.models.google_account import GoogleFile
from app.modules.google_workspace.repositories.google_repository import GoogleFileRepository
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService
from app.shared.constants import DEFAULT_UPLOAD_MAX_BYTES

_DRIVE_KINDS = {
    "sheet": "application/vnd.google-apps.spreadsheet",
    "doc": "application/vnd.google-apps.document",
    "slides": "application/vnd.google-apps.presentation",
    "pdf": "application/pdf",
}


@dataclass(frozen=True, slots=True)
class DriveFile:
    name: str
    kind: str
    url: str
    modified_at: datetime
    shared_with_me: bool


class GoogleDriveService:
    """Manages customer Drive folders, text Docs, file uploads, and ACL sharing."""

    _BASE_URL = "https://www.googleapis.com/drive/v3"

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

    async def ensure_customer_folder(self, *, customer_id: int, customer_name: str) -> GoogleFile:
        """Idempotently create or return a Drive folder for a CRM customer."""
        existing = await self._files.get_customer_folder(
            customer_id, owner_user_id=self._oauth.owner_user_id
        )
        if existing is not None:
            return existing

        token, acct = await self._oauth.get_access_token()
        metadata: dict[str, Any] = {
            "name": customer_name.strip(),
            "mimeType": "application/vnd.google-apps.folder",
        }
        if acct.root_folder_id:
            metadata["parents"] = [acct.root_folder_id]

        resp = await self._http.request(
            "POST",
            f"{self._BASE_URL}/files",
            headers={"Authorization": f"Bearer {token}"},
            params={"fields": "id,name,webViewLink"},
            json=metadata,
        )
        data = resp.json()
        folder = GoogleFile(
            customer_id=customer_id,
            owner_user_id=self._oauth.owner_user_id,
            kind="folder",
            google_id=data["id"],
            name=data.get("name", customer_name),
            url=data.get("webViewLink", f"https://drive.google.com/drive/folders/{data['id']}"),
        )
        await self._files.add(folder)
        await self._uow.commit()
        return folder

    async def create_document(
        self, *, name: str, customer_id: int | None = None, parent_folder_id: str | None = None
    ) -> GoogleFile:
        """Create an empty Google Doc in Drive and index it in SQLite."""
        token, acct = await self._oauth.get_access_token()
        metadata: dict[str, Any] = {
            "name": name,
            "mimeType": "application/vnd.google-apps.document",
        }
        parent = parent_folder_id or acct.root_folder_id
        if parent:
            metadata["parents"] = [parent]

        resp = await self._http.request(
            "POST",
            f"{self._BASE_URL}/files",
            headers={"Authorization": f"Bearer {token}"},
            params={"fields": "id,name,webViewLink"},
            json=metadata,
        )
        data = resp.json()
        doc = GoogleFile(
            customer_id=customer_id,
            owner_user_id=self._oauth.owner_user_id,
            kind="document",
            google_id=data["id"],
            name=data.get("name", name),
            url=data.get("webViewLink", f"https://docs.google.com/document/d/{data['id']}"),
        )
        await self._files.add(doc)
        await self._uow.commit()
        return doc

    async def share_file(
        self, *, google_id: str, email: str, role: str = "reader"
    ) -> dict[str, Any]:
        """Share a Drive file/folder/sheet with an email recipient."""
        token, _ = await self._oauth.get_access_token()
        resp = await self._http.request(
            "POST",
            f"{self._BASE_URL}/files/{google_id}/permissions",
            headers={"Authorization": f"Bearer {token}"},
            json={"type": "user", "role": role, "emailAddress": email.strip()},
        )
        indexed = await self._files.get_by_google_id(google_id)
        if indexed is not None and email not in indexed.shared_with_json:
            indexed.shared_with_json = [*indexed.shared_with_json, email]
            await self._uow.commit()
        return dict(resp.json())

    async def list_recent(
        self, *, query: str = "", kind: str = "", limit: int = 30
    ) -> list[DriveFile]:
        """Latest files in the person's Drive (only app-made ones without DRIVE_LIST_SCOPE)."""
        token, _ = await self._oauth.get_access_token()
        terms = ["trashed = false", "mimeType != 'application/vnd.google-apps.folder'"]
        if kind in _DRIVE_KINDS:
            terms.append(f"mimeType = '{_DRIVE_KINDS[kind]}'")
        if query.strip():
            safe = query.strip()[:100].replace("\\", "\\\\").replace("'", "\\'")
            terms.append(f"name contains '{safe}'")
        resp = await self._http.request(
            "GET",
            f"{self._BASE_URL}/files",
            headers={"Authorization": f"Bearer {token}"},
            params={
                "q": " and ".join(terms),
                "orderBy": "modifiedTime desc",
                "pageSize": str(limit),
                "fields": "files(id,name,mimeType,webViewLink,modifiedTime,ownedByMe)",
            },
        )
        labels = {mime: name for name, mime in _DRIVE_KINDS.items()}
        return [
            DriveFile(
                name=str(f.get("name", "")),
                kind=labels.get(f.get("mimeType", ""), "file"),
                url=str(f.get("webViewLink", "")),
                modified_at=datetime.fromisoformat(f["modifiedTime"]),
                shared_with_me=not f.get("ownedByMe", True),
            )
            for f in resp.json().get("files", [])
        ]

    async def list_indexed_files(
        self, *, customer_id: int | None = None, kind: str | None = None
    ) -> Sequence[GoogleFile]:
        return await self._files.list_files(
            owner_user_id=self._oauth.owner_user_id, customer_id=customer_id, kind=kind
        )

    @staticmethod
    def validate_upload_size(content: bytes) -> None:
        if len(content) > DEFAULT_UPLOAD_MAX_BYTES:
            raise ValidationError("Drive upload exceeds 25 MB limit.", code="drive_file_too_large")
