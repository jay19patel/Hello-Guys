"""Cross-module Cmd+K SearchableProvider and PortalMetricProvider implementations."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.modules.channels.models.channel_models import ChannelAccount, PendingAIReply
from app.modules.cms.models.cms_models import BlogPost, Solution
from app.modules.crm.models.crm_models import Customer, Meeting, Opportunity
from app.modules.hello_guy_ai.models.ai_models import Thread
from app.modules.pms.models.pms_models import Project, ProjectMember, Task
from app.modules.workspace_ops.models.audit_job import JobRunLog
from app.modules.workspace_ops.models.brief import Brief
from app.modules.workspace_ops.models.followup import FollowUp
from app.modules.workspace_ops.repositories.followup_repository import (
    local_day_bounds,
    visible_condition,
)
from app.modules.workspace_ops.services.followup_service import local_tz
from app.modules.workspace_ops.services.search_service import SearchHit


class WorkspaceSearchProvider:
    """Federated Cmd+K search across Follow-ups, CRM, PMS, CMS, and Briefs."""

    module_name = "workspace"

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def search(
        self, query: str, principal: AuthenticatedPrincipal, *, limit: int = 5
    ) -> list[SearchHit]:
        like = f"%{query.strip()}%"
        hits: list[SearchHit] = []
        # Same scoping as the list endpoints: Admins see all; others only their follow-ups/projects.
        is_admin = principal.role == UserRole.ADMIN
        fu_scope = true() if is_admin else visible_condition(principal.user_id)
        project_scope = (
            true()
            if is_admin
            else or_(
                Project.owner_id == principal.user_id,
                Project.id.in_(
                    select(ProjectMember.project_id).where(
                        ProjectMember.user_id == principal.user_id
                    )
                ),
            )
        )
        async with self._session_factory() as session:
            followups = (
                (
                    await session.execute(
                        select(FollowUp)
                        .where(fu_scope, or_(FollowUp.title.ilike(like), FollowUp.note.ilike(like)))
                        .order_by(FollowUp.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            for fu in followups:
                hits.append(
                    SearchHit(
                        module="followups",
                        entity_type="follow_up",
                        entity_id=str(fu.id),
                        title=fu.title,
                        subtitle=f"Follow-up · {fu.status} · {fu.priority}",
                        url="/my-day/follow-ups",
                    )
                )

            customers = (
                (
                    await session.execute(
                        select(Customer)
                        .where(
                            or_(
                                Customer.name.ilike(like),
                                Customer.company.ilike(like),
                                Customer.email.ilike(like),
                            )
                        )
                        .order_by(Customer.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            for cust in customers:
                hits.append(
                    SearchHit(
                        module="crm",
                        entity_type="customer",
                        entity_id=str(cust.id),
                        title=cust.name,
                        subtitle=cust.company or cust.phone or cust.email or "Customer",
                        url=f"/sales/customers/{cust.id}",
                    )
                )

            opps = (
                (
                    await session.execute(
                        select(Opportunity)
                        .where(
                            or_(Opportunity.title.ilike(like), Opportunity.reference.ilike(like))
                        )
                        .order_by(Opportunity.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            for opp in opps:
                hits.append(
                    SearchHit(
                        module="crm",
                        entity_type="opportunity",
                        entity_id=str(opp.id),
                        title=opp.title,
                        subtitle=f"Deal · {opp.reference} · {opp.status}",
                        url=f"/sales/deals/{opp.id}",
                    )
                )

            projects = (
                (
                    await session.execute(
                        select(Project)
                        .where(project_scope, Project.name.ilike(like))
                        .order_by(Project.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            for proj in projects:
                hits.append(
                    SearchHit(
                        module="pms",
                        entity_type="project",
                        entity_id=str(proj.id),
                        title=proj.name,
                        subtitle=f"Project · {proj.status}",
                        url=f"/projects/{proj.id}/overview",
                    )
                )

            tasks = (
                (
                    await session.execute(
                        select(Task)
                        .where(
                            Task.title.ilike(like),
                            Task.project_id.in_(select(Project.id).where(project_scope)),
                        )
                        .order_by(Task.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            for task in tasks:
                hits.append(
                    SearchHit(
                        module="pms",
                        entity_type="task",
                        entity_id=str(task.id),
                        title=task.title,
                        subtitle=f"Task · {task.status} · {task.priority}",
                        url="/projects/dash",
                    )
                )

            solutions = (
                (
                    await session.execute(
                        select(Solution)
                        .where(Solution.title.ilike(like))
                        .order_by(Solution.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            for sol in solutions:
                hits.append(
                    SearchHit(
                        module="cms",
                        entity_type="solution",
                        entity_id=str(sol.id),
                        title=sol.title,
                        subtitle="CMS Solution",
                        url="/website/dash",
                    )
                )

            posts = (
                (
                    await session.execute(
                        select(BlogPost)
                        .where(BlogPost.title.ilike(like))
                        .order_by(BlogPost.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            for post in posts:
                hits.append(
                    SearchHit(
                        module="cms",
                        entity_type="blog_post",
                        entity_id=str(post.id),
                        title=post.title,
                        subtitle=f"Blog · {post.views_count} views",
                        url="/website/dash",
                    )
                )

            briefs = (
                (
                    await session.execute(
                        select(Brief)
                        .where(Brief.title.ilike(like))
                        .order_by(Brief.id.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            for brief in briefs:
                hits.append(
                    SearchHit(
                        module="ops",
                        entity_type="brief",
                        entity_id=str(brief.id),
                        title=brief.title,
                        subtitle=f"Brief · {brief.status}",
                        url="/settings/jobs",
                    )
                )

        return hits


class WorkspacePortalMetricsProvider:
    """Aggregates live operational metrics across workspace modules."""

    module_name = "workspace_metrics"

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def metrics(self, principal: AuthenticatedPrincipal) -> dict[str, int]:
        now = datetime.now(UTC)
        day_start, day_end = local_day_bounds(now, local_tz())
        cutoff_24h = now - timedelta(hours=24)

        async with self._session_factory() as session:
            overdue_followups = int(
                (
                    await session.execute(
                        select(func.count(FollowUp.id)).where(
                            FollowUp.assigned_to_id == principal.user_id,
                            FollowUp.status == "pending",
                            FollowUp.due_at.is_not(None),
                            FollowUp.due_at < now,
                        )
                    )
                ).scalar_one()
            )
            due_today_followups = int(
                (
                    await session.execute(
                        select(func.count(FollowUp.id)).where(
                            FollowUp.assigned_to_id == principal.user_id,
                            FollowUp.status == "pending",
                            FollowUp.due_at.is_not(None),
                            FollowUp.due_at >= day_start,
                            FollowUp.due_at < day_end,
                        )
                    )
                ).scalar_one()
            )
            meetings_today = int(
                (
                    await session.execute(
                        select(func.count(Meeting.id)).where(
                            Meeting.start_at >= day_start,
                            Meeting.start_at < day_end,
                        )
                    )
                ).scalar_one()
            )
            open_projects = int(
                (await session.execute(select(func.count(Project.id)))).scalar_one()
            )
            pending_ai_replies = int(
                (
                    await session.execute(
                        select(func.count(PendingAIReply.id)).where(
                            PendingAIReply.status == "pending"
                        )
                    )
                ).scalar_one()
            )
            waiting_chats = int(
                (
                    await session.execute(
                        select(func.count(Thread.id)).where(Thread.needs_human.is_(True))
                    )
                ).scalar_one()
            )
            active_channels = int(
                (
                    await session.execute(
                        select(func.count(ChannelAccount.id)).where(
                            ChannelAccount.is_active.is_(True)
                        )
                    )
                ).scalar_one()
            )
            failed_jobs_24h = int(
                (
                    await session.execute(
                        select(func.count(JobRunLog.id)).where(
                            JobRunLog.status == "failed",
                            JobRunLog.started_at >= cutoff_24h,
                        )
                    )
                ).scalar_one()
            )
            total_jobs = int((await session.execute(select(func.count(JobRunLog.id)))).scalar_one())

        return {
            "overdue_followups": overdue_followups,
            "due_today_followups": due_today_followups,
            "meetings_today": meetings_today,
            "open_projects": open_projects,
            "pending_ai_replies": pending_ai_replies,
            "waiting_chats": waiting_chats,
            "active_channels": active_channels,
            "failed_jobs_24h": failed_jobs_24h,
            "total_jobs": total_jobs,
        }
