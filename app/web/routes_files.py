"""Files on projects, tasks, meetings, deals and customers."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from fastapi.responses import RedirectResponse

from app.core.config import get_settings
from app.core.dependencies import UnitOfWorkDep
from app.core.exceptions import NotFoundError, ValidationError
from app.modules.crm.dependencies import CalendarSyncDep
from app.modules.crm.models.crm_models import Customer, Opportunity
from app.modules.google_workspace.dependencies import GoogleDriveDep
from app.modules.pms.dependencies import ProjectServiceDep
from app.modules.workspace_ops.dependencies import AttachmentServiceDep
from app.modules.workspace_ops.services.attachment_service import FileTarget
from app.web.deps import WebSession, WebSessionDep, WebStaffDep, redirect_see_other, render_page

router = APIRouter()

MAX_FILES = 10


class FileTargets:
    """Turns "task:5" into a target, or "not found" when the person may not open that task."""

    def __init__(
        self, uow: UnitOfWorkDep, pms: ProjectServiceDep, calendar: CalendarSyncDep
    ) -> None:
        self._uow = uow
        self._pms = pms
        self._calendar = calendar

    async def resolve(self, kind: str, target_id: int, session: WebSession) -> FileTarget:
        if kind == "project":
            project = await self._pms.get_project(target_id, session.principal)
            page = f"/projects/{project.id}/files"
            return FileTarget(kind, target_id, page, f"project:{project.id}", project.name)
        if kind == "task":
            task, project = await self._pms.get_task(target_id, session.principal)
            page = f"/projects/tasks/{task.id}"
            return FileTarget(kind, target_id, page, f"project:{project.id}", project.name)
        if kind == "meeting":
            await self._calendar.get_visible(target_id, session.user.id)
            page = f"/google/meetings/{target_id}"
            return FileTarget(kind, target_id, page, "meetings", "Meetings")
        if kind == "deal":
            deal = await self._uow.session.get(Opportunity, target_id)
            customer_id, page = (deal.customer_id if deal else 0), f"/sales/deals/{target_id}"
        elif kind == "customer":
            customer_id, page = target_id, f"/sales/customers/{target_id}"
        else:
            raise NotFoundError("Not found.")
        customer = await self._uow.session.get(Customer, customer_id)
        if customer is None:
            raise NotFoundError("Not found.")
        return FileTarget(kind, target_id, page, f"customer:{customer.id}", customer.name)


FileTargetsDep = Annotated[FileTargets, Depends()]


@router.post("/web/files/{kind}/{target_id}/upload")
async def web_upload_files(
    request: Request,
    kind: str,
    target_id: int,
    session: WebStaffDep,
    targets: FileTargetsDep,
    attachments: AttachmentServiceDep,
    files: Annotated[list[UploadFile], File()],
) -> Response:
    target = await targets.resolve(kind, target_id, session)
    if len(files) > MAX_FILES:
        raise ValidationError(f"Upload up to {MAX_FILES} files at a time.", code="files.too_many")
    limit = get_settings().max_upload_bytes
    # Check them all first, so a bad one does not leave half the batch uploaded.
    loaded: list[tuple[UploadFile, bytes]] = []
    for upload in files:
        content = await upload.read(limit + 1)
        if len(content) > limit:
            raise ValidationError(
                f"{upload.filename} is larger than {limit // 1024 // 1024} MB.",
                code="files.too_large",
            )
        if not content:
            raise ValidationError(f"{upload.filename or 'The file'} is empty.", code="files.empty")
        loaded.append((upload, content))
    for upload, content in loaded:
        await attachments.upload(
            target,
            user_id=session.user.id,
            filename=upload.filename or "file",
            mime=upload.content_type or "application/octet-stream",
            content=content,
        )
    return redirect_see_other(target.page, request=request)


@router.post("/web/files/{kind}/{target_id}/create")
async def web_create_google_file(
    request: Request,
    kind: str,
    target_id: int,
    session: WebStaffDep,
    targets: FileTargetsDep,
    attachments: AttachmentServiceDep,
    name: Annotated[str, Form(min_length=1, max_length=200)],
    file_kind: Annotated[Literal["sheet", "doc", "slides"], Form()] = "sheet",
) -> Response:
    target = await targets.resolve(kind, target_id, session)
    await attachments.create_google_file(
        target, user_id=session.user.id, name=name, kind=file_kind
    )
    return redirect_see_other(target.page, request=request)


@router.post("/web/files/{kind}/{target_id}/link")
async def web_add_link(
    request: Request,
    kind: str,
    target_id: int,
    session: WebStaffDep,
    targets: FileTargetsDep,
    attachments: AttachmentServiceDep,
    url: Annotated[str, Form(max_length=2000)],
    name: Annotated[str, Form(max_length=200)] = "",
) -> Response:
    target = await targets.resolve(kind, target_id, session)
    await attachments.add_link(target, user_id=session.user.id, url=url, name=name)
    return redirect_see_other(target.page, request=request)


@router.get("/web/files/{kind}/{target_id}/pick")
async def drive_picker(
    request: Request,
    kind: str,
    target_id: int,
    session: WebStaffDep,
    targets: FileTargetsDep,
    drive: GoogleDriveDep,
    q: str = "",
) -> Response:
    """List of the person's own Drive files, loaded into the attach panel."""
    await targets.resolve(kind, target_id, session)
    found: list[Any] = await drive.list_recent(query=q, limit=15)
    return render_page(
        request,
        "_drive_picker.html",
        session=session,
        drive_files=found,
        file_target=f"{kind}/{target_id}",
    )


@router.get("/web/files/{attachment_id:int}/open")
async def open_file(
    attachment_id: int,
    session: WebSessionDep,
    targets: FileTargetsDep,
    attachments: AttachmentServiceDep,
) -> Response:
    att = await attachments.get(attachment_id)
    await targets.resolve(att.target_type, att.target_id, session)
    url = await attachments.open_url(att, user_id=session.user.id, can_edit=session.is_staff)
    return RedirectResponse(url, status_code=303)


@router.post("/web/files/{attachment_id:int}/remove")
async def web_remove_file(
    request: Request,
    attachment_id: int,
    session: WebStaffDep,
    targets: FileTargetsDep,
    attachments: AttachmentServiceDep,
) -> Response:
    att = await attachments.get(attachment_id)
    target = await targets.resolve(att.target_type, att.target_id, session)
    await attachments.remove(att)
    return redirect_see_other(target.page, request=request)
