"""FastAPI Depends() wiring for workspace_ops."""

from typing import Annotated

from fastapi import Depends

from app.core.dependencies import PortRegistryDep, RealtimeHubDep, UnitOfWorkDep
from app.modules.google_workspace.dependencies import DriveForUserDep
from app.modules.workspace_ops.repositories.brief_repository import (
    BriefCategoryRepository,
    BriefRepository,
)
from app.modules.workspace_ops.repositories.followup_repository import (
    FollowUpChannelRepository,
    FollowUpRepository,
)
from app.modules.workspace_ops.repositories.notification_repository import (
    NotificationRepository,
)
from app.modules.workspace_ops.repositories.ops_log_repository import (
    AuditLogRepository,
    JobRunLogRepository,
)
from app.modules.workspace_ops.services.attachment_service import AttachmentService
from app.modules.workspace_ops.services.audit_job_service import AuditJobService
from app.modules.workspace_ops.services.brief_service import BriefService
from app.modules.workspace_ops.services.followup_service import FollowUpService
from app.modules.workspace_ops.services.notification_service import NotificationService
from app.modules.workspace_ops.services.search_service import (
    PortalOverviewService,
    QuickSearchService,
)


def get_notification_service(uow: UnitOfWorkDep, realtime: RealtimeHubDep) -> NotificationService:
    return NotificationService(uow=uow, repo=NotificationRepository(uow.session), realtime=realtime)


def get_followup_service(uow: UnitOfWorkDep, realtime: RealtimeHubDep) -> FollowUpService:
    notifier = NotificationService(
        uow=uow, repo=NotificationRepository(uow.session), realtime=realtime
    )
    return FollowUpService(
        uow=uow,
        followups=FollowUpRepository(uow.session),
        channels=FollowUpChannelRepository(uow.session),
        notifier=notifier,
    )


def get_brief_service(uow: UnitOfWorkDep, ports: PortRegistryDep) -> BriefService:
    return BriefService(
        uow=uow,
        briefs=BriefRepository(uow.session),
        categories=BriefCategoryRepository(uow.session),
        resolvers=ports.brief_resolvers,
    )


def get_audit_job_service(uow: UnitOfWorkDep) -> AuditJobService:
    return AuditJobService(
        uow=uow,
        audits=AuditLogRepository(uow.session),
        jobs=JobRunLogRepository(uow.session),
    )


def get_search_service(ports: PortRegistryDep) -> QuickSearchService:
    return QuickSearchService(ports.search_providers)


def get_portal_service(ports: PortRegistryDep) -> PortalOverviewService:
    return PortalOverviewService(ports.portal_metric_providers)


NotificationServiceDep = Annotated[NotificationService, Depends(get_notification_service)]
FollowUpServiceDep = Annotated[FollowUpService, Depends(get_followup_service)]
BriefServiceDep = Annotated[BriefService, Depends(get_brief_service)]
AuditJobServiceDep = Annotated[AuditJobService, Depends(get_audit_job_service)]
SearchServiceDep = Annotated[QuickSearchService, Depends(get_search_service)]
PortalServiceDep = Annotated[PortalOverviewService, Depends(get_portal_service)]


def get_attachment_service(uow: UnitOfWorkDep, drive_for: DriveForUserDep) -> AttachmentService:
    return AttachmentService(uow=uow, drive_for=drive_for)


AttachmentServiceDep = Annotated[AttachmentService, Depends(get_attachment_service)]
