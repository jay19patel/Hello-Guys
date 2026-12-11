"""Async SQLAlchemy repositories for CMS entities, singleton configs, and blog engagement."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.base_repository import SQLAlchemyRepository
from app.modules.cms.models.cms_models import (
    FAQ,
    AboutBlock,
    AboutProfile,
    AboutStat,
    BlogComment,
    BlogLike,
    BlogPost,
    Project,
    ProjectSection,
    SiteSettings,
    Solution,
    TechSkill,
    Testimonial,
    WorkflowStep,
    YouTubeVideo,
)


class SiteSettingsRepository(SQLAlchemyRepository[SiteSettings, int]):
    model = SiteSettings

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, SiteSettings)

    async def get_singleton(self) -> SiteSettings:
        row = await self.get_by_id(1)
        if row is None:
            row = SiteSettings(id=1)
            await self.add(row)
        return row


class AboutRepository:
    """Data access for AboutProfile singleton, stats, and blocks."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_profile(self) -> AboutProfile:
        row = await self._session.get(AboutProfile, 1)
        if row is None:
            row = AboutProfile(id=1)
            self._session.add(row)
            await self._session.flush()
        return row

    async def list_stats(self) -> Sequence[AboutStat]:
        res = await self._session.execute(select(AboutStat).order_by(AboutStat.order.asc()))
        return res.scalars().all()

    async def list_blocks(self) -> Sequence[AboutBlock]:
        res = await self._session.execute(select(AboutBlock).order_by(AboutBlock.order.asc()))
        return res.scalars().all()


class CatalogRepository:
    """Typed helper queries across CMS catalog models."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_solutions(self, *, active_only: bool = True) -> Sequence[Solution]:
        stmt = select(Solution).order_by(Solution.order.asc(), Solution.id.asc())
        if active_only:
            stmt = stmt.where(Solution.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()

    async def get_solution_by_slug(self, slug: str) -> Solution | None:
        stmt = select(Solution).where(Solution.slug == slug)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_projects(self, *, active_only: bool = True) -> Sequence[Project]:
        stmt = (
            select(Project)
            .options(selectinload(Project.sections))
            .order_by(Project.order.asc(), Project.id.asc())
        )
        if active_only:
            stmt = stmt.where(Project.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()

    async def get_project_by_slug(self, slug: str) -> Project | None:
        stmt = select(Project).options(selectinload(Project.sections)).where(Project.slug == slug)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_skills(self, *, active_only: bool = True) -> Sequence[TechSkill]:
        stmt = select(TechSkill).order_by(TechSkill.order.asc(), TechSkill.id.asc())
        if active_only:
            stmt = stmt.where(TechSkill.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()

    async def list_testimonials(self, *, active_only: bool = True) -> Sequence[Testimonial]:
        stmt = select(Testimonial).order_by(Testimonial.order.asc(), Testimonial.id.asc())
        if active_only:
            stmt = stmt.where(Testimonial.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()

    async def list_faqs(self, *, active_only: bool = True) -> Sequence[FAQ]:
        stmt = select(FAQ).order_by(FAQ.order.asc(), FAQ.id.asc())
        if active_only:
            stmt = stmt.where(FAQ.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()

    async def list_videos(self, *, active_only: bool = True) -> Sequence[YouTubeVideo]:
        stmt = select(YouTubeVideo).order_by(YouTubeVideo.order.asc(), YouTubeVideo.id.asc())
        if active_only:
            stmt = stmt.where(YouTubeVideo.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()

    async def list_workflow_steps(self, *, active_only: bool = True) -> Sequence[WorkflowStep]:
        stmt = select(WorkflowStep).order_by(WorkflowStep.step_number.asc())
        if active_only:
            stmt = stmt.where(WorkflowStep.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()

    async def add_section(self, section: ProjectSection) -> ProjectSection:
        self._session.add(section)
        await self._session.flush()
        return section


class BlogRepository(SQLAlchemyRepository[BlogPost, int]):
    model = BlogPost

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, BlogPost)

    async def list_posts(
        self, *, published_only: bool = True, offset: int = 0, limit: int = 20
    ) -> tuple[Sequence[BlogPost], int]:
        stmt = select(BlogPost).order_by(BlogPost.published_at.desc(), BlogPost.created_at.desc())
        count_stmt = select(func.count(BlogPost.id))
        if published_only:
            stmt = stmt.where(BlogPost.is_published.is_(True))
            count_stmt = count_stmt.where(BlogPost.is_published.is_(True))
        items = (await self._session.execute(stmt.offset(offset).limit(limit))).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total

    async def get_by_slug(self, slug: str) -> BlogPost | None:
        stmt = select(BlogPost).where(BlogPost.slug == slug)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def increment_views(self, post_id: int) -> None:
        stmt = (
            update(BlogPost)
            .where(BlogPost.id == post_id)
            .values(views_count=BlogPost.views_count + 1)
        )
        await self._session.execute(stmt)

    async def toggle_like(self, post_id: int, author_hash: str) -> tuple[bool, int]:
        stmt = select(BlogLike).where(
            BlogLike.post_id == post_id, BlogLike.author_hash == author_hash
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            await self._session.delete(existing)
            await self._session.flush()
            liked = False
        else:
            self._session.add(BlogLike(post_id=post_id, author_hash=author_hash))
            await self._session.flush()
            liked = True
        total = int(
            (
                await self._session.execute(
                    select(func.count(BlogLike.id)).where(BlogLike.post_id == post_id)
                )
            ).scalar_one()
        )
        await self._session.execute(
            update(BlogPost).where(BlogPost.id == post_id).values(likes_count=total)
        )
        return liked, total

    async def last_comment_at(self, post_id: int, author_hash: str) -> datetime | None:
        stmt = (
            select(BlogComment.created_at)
            .where(BlogComment.post_id == post_id, BlogComment.author_hash == author_hash)
            .order_by(BlogComment.created_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_comments(self, post_id: int) -> Sequence[BlogComment]:
        stmt = (
            select(BlogComment)
            .where(BlogComment.post_id == post_id, BlogComment.is_approved.is_(True))
            .order_by(BlogComment.created_at.desc())
        )
        return (await self._session.execute(stmt)).scalars().all()
