"""Extended specialist AgentTools for CMS, CRM proposals, PMS health/WBS, and Ops briefs."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.modules.cms.models.cms_models import (
    FAQ,
    BlogPost,
    Solution,
    TechSkill,
)
from app.modules.cms.models.cms_models import Project as CmsProject
from app.modules.crm.models.crm_models import Customer, CustomerFact, Opportunity, Proposal, Service
from app.modules.crm.services.customer_service import CustomerService
from app.modules.crm.services.opportunity_service import OpportunityService
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext, ToolRegistry, ToolResult
from app.modules.pms.models.pms_models import Milestone, Task
from app.modules.pms.models.pms_models import Project as PmsProject
from app.modules.pms.services.pms_service import ProjectService, derive_health
from app.modules.workspace_ops.models.brief import Brief
from app.modules.workspace_ops.models.followup import FollowUp
from app.modules.workspace_ops.models.notification import GlobalNotification
from app.modules.workspace_ops.services.followup_service import local_tz
from app.shared.schemas import PageParams
from app.shared.text_utils import slugify


def register_extended_tools(
    registry: ToolRegistry,
    *,
    session: AsyncSession,
    customers: CustomerService,
    opportunities: OpportunityService,
    pms: ProjectService | None,
) -> None:
    """Register CMS, CRM estimator/triage, PMS planner, and Ops brief/followup tools."""
    from app.modules.hello_guy_ai.engine.domain_tools import FunctionalAgentTool

    # ---- CMS Tools ---------------------------------------------------------

    async def _site_content_summary(_ctx: ToolContext, _args: dict[str, Any]) -> ToolResult:
        sols = int((await session.execute(select(func.count(Solution.id)))).scalar_one())
        projs = int((await session.execute(select(func.count(CmsProject.id)))).scalar_one())
        posts = int((await session.execute(select(func.count(BlogPost.id)))).scalar_one())
        pub_posts = int(
            (
                await session.execute(
                    select(func.count(BlogPost.id)).where(BlogPost.is_published.is_(True))
                )
            ).scalar_one()
        )
        faqs = int((await session.execute(select(func.count(FAQ.id)))).scalar_one())
        skills = int((await session.execute(select(func.count(TechSkill.id)))).scalar_one())
        return ToolResult(
            ok=True,
            data={
                "solutions": sols,
                "projects": projs,
                "blog_posts_total": posts,
                "blog_posts_published": pub_posts,
                "faqs": faqs,
                "tech_skills": skills,
            },
        )

    async def _search_blog_posts(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        q = str(args.get("query") or "").strip()
        published_only = bool(args.get("published_only", False))
        limit = min(int(args.get("limit", 10)), 25)
        stmt = select(BlogPost).order_by(BlogPost.created_at.desc()).limit(limit)
        if published_only:
            stmt = stmt.where(BlogPost.is_published.is_(True))
        if q:
            stmt = stmt.where(or_(BlogPost.title.ilike(f"%{q}%"), BlogPost.content.ilike(f"%{q}%")))
        rows = (await session.execute(stmt)).scalars().all()
        return ToolResult(
            ok=True,
            data=[
                {
                    "id": p.id,
                    "title": p.title,
                    "slug": p.slug,
                    "is_published": p.is_published,
                    "views": p.views_count,
                    "likes": p.likes_count,
                }
                for p in rows
            ],
        )

    async def _get_blog_post(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        slug = str(args["slug"]).strip()
        post = (
            await session.execute(select(BlogPost).where(BlogPost.slug == slug))
        ).scalar_one_or_none()
        if post is None:
            return ToolResult(ok=False, data=None, error=f"Blog post '{slug}' not found.")
        return ToolResult(
            ok=True,
            data={
                "id": post.id,
                "title": post.title,
                "slug": post.slug,
                "excerpt": post.excerpt,
                "content": post.content[:4000],
                "is_published": post.is_published,
                "views": post.views_count,
                "likes": post.likes_count,
            },
        )

    async def _top_blog_posts(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        metric = str(args.get("metric") or "views")
        limit = min(int(args.get("limit", 5)), 15)
        col = BlogPost.likes_count if metric == "likes" else BlogPost.views_count
        stmt = select(BlogPost).order_by(col.desc()).limit(limit)
        rows = (await session.execute(stmt)).scalars().all()
        return ToolResult(
            ok=True,
            data=[
                {"title": p.title, "slug": p.slug, "views": p.views_count, "likes": p.likes_count}
                for p in rows
            ],
        )

    async def _search_projects(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        q = str(args.get("query") or "").strip()
        featured_only = bool(args.get("featured_only", False))
        limit = min(int(args.get("limit", 10)), 25)
        stmt = select(CmsProject).where(CmsProject.is_active.is_(True)).limit(limit)
        if featured_only:
            stmt = stmt.where(CmsProject.featured.is_(True))
        if q:
            stmt = stmt.where(
                or_(CmsProject.title.ilike(f"%{q}%"), CmsProject.summary.ilike(f"%{q}%"))
            )
        rows = (await session.execute(stmt)).scalars().all()
        return ToolResult(
            ok=True,
            data=[
                {
                    "title": p.title,
                    "slug": p.slug,
                    "client": p.client_name,
                    "summary": p.summary,
                    "technologies": p.technologies_json,
                }
                for p in rows
            ],
        )

    async def _search_faqs(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        q = str(args.get("query") or "").strip()
        limit = min(int(args.get("limit", 20)), 30)
        stmt = select(FAQ).where(FAQ.is_active.is_(True)).order_by(FAQ.order.asc()).limit(limit)
        if q:
            stmt = stmt.where(or_(FAQ.question.ilike(f"%{q}%"), FAQ.answer.ilike(f"%{q}%")))
        rows = (await session.execute(stmt)).scalars().all()
        return ToolResult(
            ok=True, data=[{"question": f.question, "answer": f.answer} for f in rows]
        )

    async def _list_tech_skills(_ctx: ToolContext, _args: dict[str, Any]) -> ToolResult:
        rows = (
            await session.execute(select(TechSkill).order_by(TechSkill.category, TechSkill.order))
        ).scalars().all()
        grouped: dict[str, list[str]] = {}
        for sk in rows:
            grouped.setdefault(sk.category or "General", []).append(sk.name)
        return ToolResult(ok=True, data=grouped)

    async def _list_services(_ctx: ToolContext, _args: dict[str, Any]) -> ToolResult:
        rows = (
            await session.execute(select(Solution).where(Solution.is_active.is_(True)))
        ).scalars().all()
        return ToolResult(
            ok=True,
            data=[
                {"title": s.title, "slug": s.slug, "summary": s.summary, "tech": s.tech_stack_json}
                for s in rows
            ],
        )

    async def _create_blog_draft(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        title = str(args["title"]).strip()[:200]
        base_slug = slugify(title) or "post"
        existing = (
            await session.execute(select(BlogPost).where(BlogPost.slug == base_slug))
        ).scalar_one_or_none()
        final_slug = f"{base_slug}-{int(datetime.now(UTC).timestamp())}" if existing else base_slug
        post = BlogPost(
            title=title,
            slug=final_slug,
            excerpt=str(args.get("excerpt") or "")[:300],
            content=str(args["content"]),
            tags_json=list(args.get("tags") or []),
            is_published=False,
        )
        session.add(post)
        await session.flush()
        return ToolResult(
            ok=True,
            data={"id": post.id, "title": post.title, "slug": post.slug, "url": "/website/blog"},
        )

    # ---- CRM Extended Tools ------------------------------------------------

    async def _get_opportunity(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        ref = str(args["reference"]).strip()
        stmt = select(Opportunity).where(
            or_(Opportunity.reference == ref, Opportunity.id == (int(ref) if ref.isdigit() else -1))
        )
        opp = (await session.execute(stmt)).scalar_one_or_none()
        if opp is None:
            return ToolResult(ok=False, data=None, error=f"Opportunity '{ref}' not found.")
        cust = await session.get(Customer, opp.customer_id)
        return ToolResult(
            ok=True,
            data={
                "id": opp.id,
                "reference": opp.reference,
                "title": opp.title,
                "status": opp.status,
                "details": opp.details,
                "estimated_value": str(opp.estimated_value),
                "currency": opp.currency,
                "customer": (
                    {"id": cust.id, "name": cust.name, "email": cust.email} if cust else None
                ),
            },
        )

    async def _update_opportunity_status(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        ref = str(args["reference"]).strip()
        opp = (
            await session.execute(select(Opportunity).where(Opportunity.reference == ref))
        ).scalar_one_or_none()
        if opp is None:
            return ToolResult(ok=False, data=None, error=f"Opportunity '{ref}' not found.")
        updated = await opportunities.set_status(
            opp_id=opp.id,
            new_status=str(args["status"]),
            lost_reason=str(args.get("note") or ""),
            actor_id=ctx.user_id,
        )
        return ToolResult(
            ok=True,
            data={"id": updated.id, "reference": updated.reference, "status": updated.status},
        )

    async def _list_crm_services(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        active_only = bool(args.get("active_only", True))
        stmt = select(Service)
        if active_only:
            stmt = stmt.where(Service.is_active.is_(True))
        rows = (await session.execute(stmt)).scalars().all()
        return ToolResult(ok=True, data=[{"id": s.id, "name": s.name} for s in rows])

    async def _get_talking_points(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        raw = str(args["customer"]).strip()
        cust = None
        if raw.isdigit():
            cust = await session.get(Customer, int(raw))
        if cust is None:
            cust = (
                await session.execute(
                    select(Customer).where(Customer.name.ilike(f"%{raw}%")).limit(1)
                )
            ).scalar_one_or_none()
        if cust is None:
            return ToolResult(ok=False, data=None, error=f"Customer '{raw}' not found.")
        facts = await customers.get_talking_points(cust.id)
        return ToolResult(
            ok=True,
            data={
                "customer_id": cust.id,
                "name": cust.name,
                "facts": [
                    {"kind": f.kind, "text": f.text, "importance": f.importance} for f in facts
                ],
            },
        )

    async def _customers_needing_attention(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        limit = min(int(args.get("limit", 10)), 25)
        stmt = (
            select(Customer.id, Customer.name, func.count(CustomerFact.id))
            .join(CustomerFact, CustomerFact.customer_id == Customer.id)
            .where(CustomerFact.resolved_at.is_(None))
            .group_by(Customer.id)
            .order_by(func.count(CustomerFact.id).desc())
            .limit(limit)
        )
        rows = (await session.execute(stmt)).all()
        return ToolResult(
            ok=True,
            data=[
                {"customer_id": cid, "name": name, "open_facts": int(cnt)}
                for cid, name, cnt in rows
            ],
        )

    async def _save_estimate(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        ref = str(args["reference"]).strip()
        opp = (
            await session.execute(select(Opportunity).where(Opportunity.reference == ref))
        ).scalar_one_or_none()
        if opp is None:
            return ToolResult(ok=False, data=None, error=f"Opportunity '{ref}' not found.")
        line_items = list(args.get("line_items") or [])
        total_hours = sum(
            Decimal(str(it.get("hours", 0))) for it in line_items if isinstance(it, dict)
        )
        rate = Decimal(str(args.get("hourly_rate", 0)))
        amount = sum(
            Decimal(str(it.get("amount", Decimal(str(it.get("hours", 0))) * rate)))
            for it in line_items
            if isinstance(it, dict)
        )
        prop = Proposal(
            opportunity_id=opp.id,
            title=str(args.get("title") or f"Estimate for {opp.title}")[:200],
            status="draft",
            hourly_rate=rate,
            total_hours=total_hours,
            total_amount=amount,
            currency=str(args.get("currency") or opp.currency or "INR"),
            line_items_json=line_items,
            assumptions=str(args.get("assumptions") or ""),
        )
        session.add(prop)
        await session.flush()
        return ToolResult(
            ok=True,
            data={
                "proposal_id": prop.id,
                "total_hours": str(total_hours),
                "total_amount": str(amount),
            },
        )

    async def _create_requirements_doc(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        brief = Brief(
            title=str(args["title"])[:240],
            body_markdown=str(args["content"]),
            target_type="opportunity",
            target_id=str(args.get("reference") or ""),
            app_scope="crm",
            source=f"ai:{ctx.agent_id}",
            for_user_id=ctx.user_id,
            created_by_id=ctx.user_id,
        )
        session.add(brief)
        await session.flush()
        return ToolResult(ok=True, data={"brief_id": brief.id, "title": brief.title})

    # ---- PMS Extended Tools ------------------------------------------------

    async def _project_health(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        pid = int(args.get("project_id", 0))
        stmt = select(PmsProject) if pid <= 0 else select(PmsProject).where(PmsProject.id == pid)
        projects = (await session.execute(stmt.limit(20))).scalars().all()
        today = datetime.now(local_tz()).date()
        report: list[dict[str, Any]] = []
        for p in projects:
            tasks = (
                await session.execute(select(Task).where(Task.project_id == p.id))
            ).scalars().all()
            total = len(tasks)
            done = sum(1 for t in tasks if t.status == "done")
            overdue = sum(
                1 for t in tasks if t.due_date and t.due_date < today and t.status != "done"
            )
            report.append(
                {
                    "id": p.id,
                    "name": p.name,
                    "status": p.status,
                    "health": derive_health(
                        manual=p.health,
                        project_due=p.due_date,
                        total=total,
                        done=done,
                        overdue=overdue,
                        today=today,
                    ),
                    "progress_pct": round(done / total * 100) if total else 0,
                    "total_tasks": total,
                    "done_tasks": done,
                    "overdue_tasks": overdue,
                    "due_date": p.due_date.isoformat() if p.due_date else None,
                }
            )
        return ToolResult(ok=True, data=report)

    async def _get_project(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        if pms is None:
            return ToolResult(ok=False, data=None, error="PMS service not wired.")
        pid = int(args["project_id"])
        actor = AuthenticatedPrincipal(user_id=ctx.user_id or 0, username="ai", role=UserRole.ADMIN)
        tasks = await pms.list_tasks(pid, actor)
        milestones = await pms.list_milestones(pid, actor)
        return ToolResult(
            ok=True,
            data={
                "project_id": pid,
                "milestones": [
                    {"id": m.id, "title": m.title, "due_date": str(m.due_date)}
                    for m in milestones
                ],
                "tasks": [
                    {"id": t.id, "title": t.title, "status": t.status, "priority": t.priority}
                    for t in tasks
                ],
            },
        )

    async def _list_tasks(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        pid = args.get("project_id")
        status_f = args.get("status")
        stmt = select(Task).limit(30)
        if pid:
            stmt = stmt.where(Task.project_id == int(pid))
        if status_f:
            stmt = stmt.where(Task.status == str(status_f))
        rows = (await session.execute(stmt)).scalars().all()
        return ToolResult(
            ok=True,
            data=[
                {
                    "id": t.id,
                    "project_id": t.project_id,
                    "title": t.title,
                    "status": t.status,
                    "priority": t.priority,
                    "due_date": t.due_date.isoformat() if t.due_date else None,
                }
                for t in rows
            ],
        )

    async def _create_task(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        if pms is None:
            return ToolResult(ok=False, data=None, error="PMS service not wired.")
        actor = AuthenticatedPrincipal(user_id=ctx.user_id or 0, username="ai", role=UserRole.ADMIN)
        t = await pms.create_task(
            project_id=int(args["project_id"]),
            actor=actor,
            title=str(args["title"]),
            description=str(args.get("description") or ""),
            priority=str(args.get("priority") or "medium"),
            due_date=date.fromisoformat(args["due_date"]) if args.get("due_date") else None,
            expected_hours=Decimal(str(args.get("expected_hours", "4"))),
        )
        return ToolResult(ok=True, data={"id": t.id, "title": t.title, "status": t.status})

    async def _update_task(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        if pms is None:
            return ToolResult(ok=False, data=None, error="PMS service not wired.")
        actor = AuthenticatedPrincipal(user_id=ctx.user_id or 0, username="ai", role=UserRole.ADMIN)
        t = await pms.update_task(
            int(args["task_id"]),
            actor=actor,
            status=args.get("status"),
            priority=args.get("priority"),
        )
        return ToolResult(ok=True, data={"id": t.id, "title": t.title, "status": t.status})

    async def _add_milestones(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        if pms is None:
            return ToolResult(ok=False, data=None, error="PMS service not wired.")
        actor = AuthenticatedPrincipal(user_id=ctx.user_id or 0, username="ai", role=UserRole.ADMIN)
        pid = int(args["project_id"])
        created: list[dict[str, Any]] = []
        for item in args.get("milestones") or []:
            if not isinstance(item, dict) or not item.get("title"):
                continue
            due = date.fromisoformat(item["due_date"]) if item.get("due_date") else None
            ms: Milestone = await pms.add_milestone(
                project_id=pid, title=str(item["title"]), due_date=due, actor=actor
            )
            created.append({"id": ms.id, "title": ms.title})
        return ToolResult(ok=True, data=created)

    # ---- Workspace Ops Tools -----------------------------------------------

    async def _list_follow_ups(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        status_f = str(args.get("status") or "pending")
        limit = min(int(args.get("limit", 15)), 40)
        stmt = select(FollowUp).order_by(FollowUp.created_at.desc()).limit(limit)
        if status_f in ("pending", "done", "snoozed"):
            stmt = stmt.where(FollowUp.status == status_f)
        rows = (await session.execute(stmt)).scalars().all()
        return ToolResult(
            ok=True,
            data=[
                {
                    "id": f.id,
                    "title": f.title,
                    "status": f.status,
                    "priority": f.priority,
                    "due_at": f.due_at.isoformat() if f.due_at else None,
                }
                for f in rows
            ],
        )

    async def _send_global_notification(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        if ctx.user_id is None:
            return ToolResult(ok=False, data=None, error="No target user.")
        notif = GlobalNotification(
            user_id=ctx.user_id,
            title=str(args["title"])[:200],
            body=str(args.get("body") or "")[:500],
            url=str(args.get("url") or "/my-day/notifications")[:500],
            category="ai",
        )
        session.add(notif)
        await session.flush()
        return ToolResult(ok=True, data={"notification_id": notif.id})

    async def _save_brief(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        brief = Brief(
            title=str(args["title"])[:240],
            body_markdown=str(args["body_markdown"]),
            target_type=str(args.get("target_type") or "workspace"),
            target_id=str(args.get("target_id") or "today"),
            app_scope=str(args.get("app_scope") or "workspace"),
            source=f"ai:{ctx.agent_id}",
            for_user_id=ctx.user_id,
            created_by_id=ctx.user_id,
        )
        session.add(brief)
        await session.flush()
        return ToolResult(ok=True, data={"brief_id": brief.id, "title": brief.title})

    async def _list_briefs(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        limit = min(int(args.get("limit", 10)), 25)
        rows = (
            await session.execute(select(Brief).order_by(Brief.created_at.desc()).limit(limit))
        ).scalars().all()
        return ToolResult(
            ok=True,
            data=[
                {"id": b.id, "title": b.title, "scope": b.app_scope, "status": b.status}
                for b in rows
            ],
        )

    def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {"type": "object", "properties": props}
        if required:
            out["required"] = required
        return out

    specs: list[tuple[str, str, dict[str, Any], Any]] = [
        ("site_content_summary", "Get CMS counts.", _obj({}), _site_content_summary),
        (
            "search_blog_posts",
            "Search CMS blog posts by query.",
            _obj({"query": {"type": "string"}, "published_only": {"type": "boolean"}, "limit": {"type": "integer"}}),  # noqa: E501
            _search_blog_posts,
        ),
        (
            "get_blog_post",
            "Read a single CMS blog post by slug.",
            _obj({"slug": {"type": "string"}}, ["slug"]),
            _get_blog_post,
        ),
        (
            "top_blog_posts",
            "List top blog posts by views or likes.",
            _obj({"metric": {"type": "string"}, "limit": {"type": "integer"}}),
            _top_blog_posts,
        ),
        (
            "search_projects",
            "Search CMS portfolio projects.",
            _obj({"query": {"type": "string"}, "featured_only": {"type": "boolean"}, "limit": {"type": "integer"}}),  # noqa: E501
            _search_projects,
        ),
        (
            "search_faqs",
            "Search published FAQs.",
            _obj({"query": {"type": "string"}, "limit": {"type": "integer"}}),
            _search_faqs,
        ),
        ("list_tech_skills", "List agency tech stack skills.", _obj({}), _list_tech_skills),
        ("list_services", "List active CMS agency solutions/services.", _obj({}), _list_services),
        (
            "create_blog_draft",
            "Save an unpublished CMS blog post draft.",
            _obj({"title": {"type": "string"}, "content": {"type": "string"}, "excerpt": {"type": "string"}}, ["title", "content"]),  # noqa: E501
            _create_blog_draft,
        ),
        (
            "get_opportunity",
            "Get full details for a CRM opportunity by reference or ID.",
            _obj({"reference": {"type": "string"}}, ["reference"]),
            _get_opportunity,
        ),
        (
            "update_opportunity_status",
            "Update a CRM opportunity status.",
            _obj({"reference": {"type": "string"}, "status": {"type": "string"}, "note": {"type": "string"}}, ["reference", "status"]),  # noqa: E501
            _update_opportunity_status,
        ),
        (
            "list_crm_services",
            "List active CRM service categories.",
            _obj({"active_only": {"type": "boolean"}}),
            _list_crm_services,
        ),
        (
            "get_talking_points",
            "Read remembered facts and talking points for a CRM customer.",
            _obj({"customer": {"type": "string"}}, ["customer"]),
            _get_talking_points,
        ),
        (
            "customers_needing_attention",
            "List customers with unresolved talking-point facts.",
            _obj({"limit": {"type": "integer"}}),
            _customers_needing_attention,
        ),
        (
            "save_estimate",
            "Save a draft hour-based estimate/proposal on an opportunity.",
            _obj({"reference": {"type": "string"}, "title": {"type": "string"}, "hourly_rate": {"type": "number"}, "line_items": {"type": "array", "items": {"type": "object"}}, "assumptions": {"type": "string"}}, ["reference", "line_items"]),  # noqa: E501
            _save_estimate,
        ),
        (
            "create_requirements_doc",
            "Save a BRD/FRD/SOW requirements brief for an opportunity.",
            _obj({"title": {"type": "string"}, "content": {"type": "string"}, "reference": {"type": "string"}}, ["title", "content"]),  # noqa: E501
            _create_requirements_doc,
        ),
        (
            "project_health",
            "Check progress and overdue tasks for PMS projects (project_id=0 for all).",
            _obj({"project_id": {"type": "integer"}}),
            _project_health,
        ),
        (
            "get_project",
            "List milestones and tasks for a PMS project.",
            _obj({"project_id": {"type": "integer"}}, ["project_id"]),
            _get_project,
        ),
        (
            "list_tasks",
            "List PMS tasks filtered optionally by project_id or status.",
            _obj({"project_id": {"type": "integer"}, "status": {"type": "string"}}),
            _list_tasks,
        ),
        (
            "create_task",
            "Create a new PMS task in a project.",
            _obj({"project_id": {"type": "integer"}, "title": {"type": "string"}, "description": {"type": "string"}, "priority": {"type": "string"}, "due_date": {"type": "string"}, "expected_hours": {"type": "number"}}, ["project_id", "title"]),  # noqa: E501
            _create_task,
        ),
        (
            "update_task",
            "Update a PMS task status or priority.",
            _obj({"task_id": {"type": "integer"}, "status": {"type": "string"}, "priority": {"type": "string"}}, ["task_id"]),  # noqa: E501
            _update_task,
        ),
        (
            "add_milestones",
            "Add milestones to a PMS project.",
            _obj({"project_id": {"type": "integer"}, "milestones": {"type": "array", "items": {"type": "object"}}}, ["project_id", "milestones"]),  # noqa: E501
            _add_milestones,
        ),
        (
            "list_follow_ups",
            "List workspace follow-up reminders.",
            _obj({"status": {"type": "string"}, "limit": {"type": "integer"}}),
            _list_follow_ups,
        ),
        (
            "send_global_notification",
            "Send an in-app notification to the current user.",
            _obj({"title": {"type": "string"}, "body": {"type": "string"}, "url": {"type": "string"}}, ["title"]),  # noqa: E501
            _send_global_notification,
        ),
        (
            "save_brief",
            "Save a markdown operational brief.",
            _obj({"title": {"type": "string"}, "body_markdown": {"type": "string"}, "app_scope": {"type": "string"}}, ["title", "body_markdown"]),  # noqa: E501
            _save_brief,
        ),
        (
            "list_briefs",
            "List recent saved operational briefs.",
            _obj({"limit": {"type": "integer"}}),
            _list_briefs,
        ),
    ]
    _ = PageParams
    for name, desc, schema, fn in specs:
        registry.register(
            FunctionalAgentTool(name=name, description=desc, parameters_schema=schema, handler=fn)
        )
