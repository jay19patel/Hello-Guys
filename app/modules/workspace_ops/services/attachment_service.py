"""Attach files: upload to Drive, create a Google file, or keep a link."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
import structlog
from sqlalchemy import select, tuple_

from app.core.base_service import BaseService
from app.core.exceptions import AppError, NotFoundError, ValidationError
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.models.user import User
from app.modules.google_workspace.models import GoogleUserAccount
from app.modules.google_workspace.services.drive_service import (
    GoogleDriveService,
    NewDriveFile,
    kind_of_mime,
)
from app.modules.workspace_ops.models.attachment import Attachment

logger = structlog.get_logger(__name__)

DriveFor = Callable[[int], GoogleDriveService]
_GOOGLE_PATHS = {"spreadsheets": "sheet", "document": "doc", "presentation": "slides"}
_GOOGLE_ID_RE = re.compile(r"/d/([\w-]{10,})")


@dataclass(frozen=True, slots=True)
class FileTarget:
    """What files are attached to. The caller has checked that the person may open it."""

    type: str  # project, task, meeting, deal, customer
    id: int
    page: str  # where the person goes back to
    folder_key: str  # Drive folder, shared by a project and its tasks
    folder_name: str


class AttachmentService(BaseService):
    def __init__(self, *, uow: SQLAlchemyUnitOfWork, drive_for: DriveFor) -> None:
        self._uow = uow
        self._drive_for = drive_for

    async def list_for(self, targets: list[tuple[str, int]]) -> list[Attachment]:
        stmt = (
            select(Attachment)
            .where(tuple_(Attachment.target_type, Attachment.target_id).in_(targets))
            .order_by(Attachment.id.desc())
        )
        return list((await self._uow.session.execute(stmt)).scalars())

    async def get(self, attachment_id: int) -> Attachment:
        att = await self._uow.session.get(Attachment, attachment_id)
        if att is None:
            raise NotFoundError("File not found.", code="files.not_found")
        return att

    async def upload(
        self, target: FileTarget, *, user_id: int, filename: str, mime: str, content: bytes
    ) -> Attachment:
        name = (filename.replace("\\", "/").rsplit("/", 1)[-1].strip() or "file")[:255]
        if not content:
            raise ValidationError(f"{name} is empty.", code="files.empty")
        drive = self._drive_for(user_id)
        folder = await drive.app_folder(target.folder_name, key=target.folder_key)
        made = await drive.upload(name=name, mime=mime, content=content, folder_id=folder)
        return await self._save_drive_file(target, made, name, kind_of_mime(mime), user_id)

    async def create_google_file(
        self, target: FileTarget, *, user_id: int, name: str, kind: str
    ) -> Attachment:
        drive = self._drive_for(user_id)
        folder = await drive.app_folder(target.folder_name, key=target.folder_key)
        made = await drive.create_file(name=name.strip(), kind=kind, folder_id=folder)
        return await self._save_drive_file(target, made, name.strip(), kind, user_id)

    async def _save_drive_file(
        self, target: FileTarget, made: NewDriveFile, name: str, kind: str, user_id: int
    ) -> Attachment:
        return await self._save(
            Attachment(
                target_type=target.type,
                target_id=target.id,
                name=name,
                kind=kind,
                url=made.url,
                google_id=made.google_id,
                owner_user_id=user_id,
                added_by_id=user_id,
            )
        )

    async def add_link(
        self, target: FileTarget, *, user_id: int, url: str, name: str = ""
    ) -> Attachment:
        """Any web address. Google links get their file's real name when Google tells us."""
        url = url.strip()
        try:
            parts = urlsplit(url)
            host = parts.hostname or ""
        except ValueError:
            host = ""
        if not host or parts.scheme not in ("http", "https") or re.search(r"\s", url):
            raise ValidationError(
                "Paste a full link that starts with https://", code="files.bad_link"
            )
        kind = "link"
        if host == "docs.google.com":
            kind = _GOOGLE_PATHS.get(parts.path.strip("/").split("/")[0], "file")
        elif host == "drive.google.com":
            kind = "file"
        found = _GOOGLE_ID_RE.search(parts.path)
        if not name.strip() and kind != "link" and found:
            try:
                name = await self._drive_for(user_id).file_name(found[1])
            except (AppError, httpx.HTTPError):
                logger.info("drive_link_name_unknown")
        return await self._save(
            Attachment(
                target_type=target.type,
                target_id=target.id,
                name=(name.strip() or f"{host}{parts.path}".rstrip("/"))[:255],
                kind=kind,
                url=url,
                added_by_id=user_id,
            )
        )

    async def _save(self, att: Attachment) -> Attachment:
        self._uow.session.add(att)
        await self._uow.commit()
        return att

    async def remove(self, att: Attachment) -> None:
        """Forget the file here; the original stays in Drive."""
        await self._uow.session.delete(att)
        await self._uow.commit()

    async def open_url(self, att: Attachment, *, user_id: int, can_edit: bool) -> str:
        """Address to send the person to, first giving them access to a colleague's file."""
        owner = att.owner_user_id
        if not att.google_id or owner in (None, user_id) or user_id in att.shared_with_json:
            return att.url
        session = self._uow.session
        account = await session.get(GoogleUserAccount, user_id)
        user = await session.get(User, user_id)
        email = (account.email if account else "") or (user.email if user else "")
        try:
            await self._drive_for(owner or 0).share_file(
                google_id=att.google_id,
                email=email,
                role="writer" if can_edit else "reader",
                notify=False,
            )
        except Exception:
            # Google then shows its own "Request access" page, which still works.
            logger.warning("attachment_share_failed", attachment_id=att.id, exc_info=True)
        else:
            att.shared_with_json = [*att.shared_with_json, user_id]
            await self._uow.commit()
        return att.url
