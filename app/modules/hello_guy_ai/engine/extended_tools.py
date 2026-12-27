"""Specialist AgentTools for CMS content, requirements docs, notifications and Ops briefs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.cms.models.cms_models import (
    FAQ,
    BlogPost,
    Solution,
    TechSkill,
)
from app.modules.cms.models.cms_models import Project as CmsProject
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext, ToolRegistry, ToolResult
from app.modules.workspace_ops.models.brief import Brief
from app.modules.workspace_ops.models.notification import GlobalNotification
from app.shared.text_utils import slugify


def register_extended_tools(registry: ToolRegistry, *, session: AsyncSession) -> None:
    """Register CMS, requirements-doc, notification and Ops brief tools."""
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
            (await session.execute(select(TechSkill).order_by(TechSkill.category, TechSkill.order)))
            .scalars()
            .all()
        )
        grouped: dict[str, list[str]] = {}
        for sk in rows:
            grouped.setdefault(sk.category or "General", []).append(sk.name)
        return ToolResult(ok=True, data=grouped)

    async def _list_services(_ctx: ToolContext, _args: dict[str, Any]) -> ToolResult:
        rows = (
            (await session.execute(select(Solution).where(Solution.is_active.is_(True))))
            .scalars()
            .all()
        )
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

    # ---- Requirements docs -------------------------------------------------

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

    # ---- Workspace Ops Tools -----------------------------------------------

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
            (await session.execute(select(Brief).order_by(Brief.created_at.desc()).limit(limit)))
            .scalars()
            .all()
        )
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
            _obj(
                {
                    "query": {"type": "string"},
                    "published_only": {"type": "boolean"},
                    "limit": {"type": "integer"},
                }
            ),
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
            _obj(
                {
                    "query": {"type": "string"},
                    "featured_only": {"type": "boolean"},
                    "limit": {"type": "integer"},
                }
            ),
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
            _obj(
                {
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "excerpt": {"type": "string"},
                },
                ["title", "content"],
            ),
            _create_blog_draft,
        ),
        (
            "create_requirements_doc",
            "Save a BRD/FRD/SOW requirements brief for an opportunity.",
            _obj(
                {
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "reference": {"type": "string"},
                },
                ["title", "content"],
            ),
            _create_requirements_doc,
        ),
        (
            "send_global_notification",
            "Send an in-app notification to the current user.",
            _obj(
                {
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                    "url": {"type": "string"},
                },
                ["title"],
            ),
            _send_global_notification,
        ),
        (
            "save_brief",
            "Save a markdown operational brief.",
            _obj(
                {
                    "title": {"type": "string"},
                    "body_markdown": {"type": "string"},
                    "app_scope": {"type": "string"},
                },
                ["title", "body_markdown"],
            ),
            _save_brief,
        ),
        (
            "list_briefs",
            "List recent saved operational briefs.",
            _obj({"limit": {"type": "integer"}}),
            _list_briefs,
        ),
    ]
    for name, desc, schema, fn in specs:
        registry.register(
            FunctionalAgentTool(name=name, description=desc, parameters_schema=schema, handler=fn)
        )
