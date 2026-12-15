"""Public CMS read service, Studio CRUD, and blog engagement service."""

from datetime import UTC, datetime
from typing import Any

from app.core.base_service import BaseService
from app.core.cache import CachePort
from app.core.exceptions import NotFoundError
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.cms.exceptions import (
    CmsFeatureDisabledError,
    EngagementCooldownError,
    MaintenanceModeError,
    SlugConflictError,
)
from app.modules.cms.models.cms_models import (
    FAQ,
    AboutBlock,
    AboutStat,
    BlogComment,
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
from app.modules.cms.repositories.cms_repository import (
    AboutRepository,
    BlogRepository,
    CatalogRepository,
    SiteSettingsRepository,
)
from app.modules.cms.services.knowledge_sync import KnowledgeSyncPort
from app.modules.hello_guy_ai.services.ai_mode import ensure_ai_enabled, is_ai_enabled
from app.shared.schemas import Page, PageParams
from app.shared.text_utils import salted_ip_hash, slugify


class PublicCmsService(BaseService):
    """Serves gated, cached public CMS views with maintenance mode & per-API switches."""

    CACHE_NS = "cms_public"

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        site_repo: SiteSettingsRepository,
        about_repo: AboutRepository,
        catalog_repo: CatalogRepository,
        blog_repo: BlogRepository,
        cache: CachePort,
    ) -> None:
        self._uow = uow
        self._site = site_repo
        self._about = about_repo
        self._catalog = catalog_repo
        self._blog = blog_repo
        self._cache = cache

    async def get_settings_or_fail(self, *, toggle_field: str | None = None) -> SiteSettings:
        settings = await self._site.get_singleton()
        await self._uow.commit()
        if settings.maintenance_mode:
            raise MaintenanceModeError(
                settings.maintenance_message or "Site is temporarily under maintenance."
            )
        if toggle_field and not getattr(settings, toggle_field, True):
            raise CmsFeatureDisabledError(f"CMS section '{toggle_field}' is currently disabled.")
        return settings

    async def get_home_overview(self) -> dict[str, Any]:
        settings = await self.get_settings_or_fail()
        solutions = await self._catalog.list_solutions(active_only=True)
        projects = await self._catalog.list_projects(active_only=True)
        skills = await self._catalog.list_skills(active_only=True)
        faqs = await self._catalog.list_faqs(active_only=True)
        testimonials = await self._catalog.list_testimonials(active_only=True)
        posts, _ = await self._blog.list_posts(published_only=True, limit=6)
        return {
            "brand_name": settings.brand_name,
            "tagline": settings.tagline,
            "chat_ai_replies": settings.chat_ai_replies,
            "solutions": solutions,
            "projects": projects,
            "skills": skills,
            "faqs": faqs,
            "testimonials": testimonials,
            "recent_posts": posts,
        }

    async def list_solutions(self) -> list[Solution]:
        await self.get_settings_or_fail(toggle_field="api_solutions_enabled")
        return list(await self._catalog.list_solutions(active_only=True))

    async def list_projects(self) -> list[Project]:
        await self.get_settings_or_fail(toggle_field="api_projects_enabled")
        return list(await self._catalog.list_projects(active_only=True))

    async def get_project(self, slug: str) -> Project:
        await self.get_settings_or_fail(toggle_field="api_projects_enabled")
        proj = await self._catalog.get_project_by_slug(slug)
        if proj is None or not proj.is_active:
            raise NotFoundError(f"Project '{slug}' not found.", code="cms.project_not_found")
        return proj

    async def list_skills(self) -> list[TechSkill]:
        await self.get_settings_or_fail(toggle_field="api_skills_enabled")
        return list(await self._catalog.list_skills(active_only=True))

    async def list_faqs(self) -> list[FAQ]:
        await self.get_settings_or_fail(toggle_field="api_faqs_enabled")
        return list(await self._catalog.list_faqs(active_only=True))

    async def list_testimonials(self) -> list[Testimonial]:
        await self.get_settings_or_fail(toggle_field="api_testimonials_enabled")
        return list(await self._catalog.list_testimonials(active_only=True))

    async def list_videos(self) -> list[YouTubeVideo]:
        await self.get_settings_or_fail(toggle_field="api_videos_enabled")
        return list(await self._catalog.list_videos(active_only=True))

    async def list_workflow_steps(self) -> list[WorkflowStep]:
        await self.get_settings_or_fail(toggle_field="api_workflow_enabled")
        return list(await self._catalog.list_workflow_steps(active_only=True))

    async def get_about_bundle(self) -> dict[str, object]:
        await self.get_settings_or_fail(toggle_field="api_about_enabled")
        return {
            "profile": await self._about.get_profile(),
            "stats": list(await self._about.list_stats()),
            "blocks": list(await self._about.list_blocks()),
        }

    async def list_blog_posts(self, params: PageParams) -> Page[BlogPost]:
        await self.get_settings_or_fail(toggle_field="api_blog_enabled")
        items, total = await self._blog.list_posts(
            published_only=True, offset=params.offset, limit=params.page_size
        )
        return self.paginate(list(items), total, params)

    async def read_blog_post(self, slug: str) -> BlogPost:
        await self.get_settings_or_fail(toggle_field="api_blog_enabled")
        post = await self._blog.get_by_slug(slug)
        if post is None or not post.is_published:
            raise NotFoundError(f"Blog post '{slug}' not found.", code="cms.post_not_found")
        await self._blog.increment_views(post.id)
        await self._uow.commit()
        await self._uow.session.refresh(post)
        return post


class BlogEngagementService:
    """Manages blog likes (deduped by salted IP hash) and 15s comment cooldowns."""

    COOLDOWN_SECONDS = 15

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        blog_repo: BlogRepository,
        salt: str,
    ) -> None:
        self._uow = uow
        self._blog = blog_repo
        self._salt = salt

    async def _published_post(self, slug: str) -> BlogPost:
        post = await self._blog.get_by_slug(slug)
        if post is None or not post.is_published:
            raise NotFoundError(f"Blog post '{slug}' not found.", code="cms.post_not_found")
        return post

    async def get_engagement(self, slug: str) -> dict[str, object]:
        post = await self._published_post(slug)
        comments = await self._blog.list_comments(post.id)
        return {
            "likes_count": post.likes_count,
            "views_count": post.views_count,
            "comments": comments,
        }

    async def toggle_like(self, *, slug: str, client_ip: str) -> dict[str, object]:
        post = await self._published_post(slug)
        visitor_hash = salted_ip_hash(client_ip, salt=self._salt)
        liked, count = await self._blog.toggle_like(post.id, visitor_hash)
        await self._uow.commit()
        return {"liked": liked, "likes_count": count}

    async def post_comment(
        self, *, slug: str, author_name: str, body: str, client_ip: str
    ) -> BlogComment:
        post = await self._published_post(slug)
        visitor_hash = salted_ip_hash(client_ip, salt=self._salt)
        last_at = await self._blog.last_comment_at(post.id, visitor_hash)
        if last_at is not None:
            norm = last_at.replace(tzinfo=UTC) if last_at.tzinfo is None else last_at
            if (datetime.now(UTC) - norm).total_seconds() < self.COOLDOWN_SECONDS:
                raise EngagementCooldownError("Please wait 15 seconds between comments.")

        comment = BlogComment(
            post_id=post.id,
            author_name=author_name.strip(),
            author_hash=visitor_hash,
            body=body.strip(),
            is_approved=True,
        )
        self._blog._session.add(comment)
        await self._uow.commit()
        return comment


class CmsStudioService(BaseService):
    """Authenticated CMS Studio CRUD triggering cache bump + SQLite AI Knowledge sync."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        site_repo: SiteSettingsRepository,
        about_repo: AboutRepository,
        catalog_repo: CatalogRepository,
        blog_repo: BlogRepository,
        cache: CachePort,
        knowledge_sync: KnowledgeSyncPort,
    ) -> None:
        self._uow = uow
        self._site = site_repo
        self._about = about_repo
        self._catalog = catalog_repo
        self._blog = blog_repo
        self._cache = cache
        self._kb_sync = knowledge_sync

    async def _after_mutation(self) -> None:
        await self._cache.bump_namespace_version(PublicCmsService.CACHE_NS)
        if await is_ai_enabled(self._uow.session):
            await self._kb_sync.sync_company_knowledge()

    async def update_site_settings(self, updates: dict[str, object]) -> SiteSettings:
        settings = await self._site.get_singleton()
        for key, value in updates.items():
            if value is not None and hasattr(settings, key):
                setattr(settings, key, value)
        await self._uow.commit()
        await self._after_mutation()
        return settings

    async def update_about_profile(
        self, *, headline: str, bio: str, mission: str
    ) -> dict[str, object]:
        profile = await self._about.get_profile()
        profile.headline = headline
        profile.bio = bio
        profile.mission = mission
        await self._uow.commit()
        await self._after_mutation()
        return {"headline": profile.headline, "bio": profile.bio, "mission": profile.mission}

    async def create_solution(
        self, *, title: str, slug: str, summary: str, description: str, tech_stack: list[str]
    ) -> Solution:
        final_slug = slug.strip() or slugify(title)
        if await self._catalog.get_solution_by_slug(final_slug) is not None:
            raise SlugConflictError(f"Solution slug '{final_slug}' already exists.")
        sol = Solution(
            title=title.strip(),
            slug=final_slug,
            summary=summary,
            description=description,
            tech_stack_json=tech_stack,
        )
        self._uow.session.add(sol)
        await self._uow.commit()
        await self._after_mutation()
        return sol

    async def create_project(
        self,
        *,
        title: str,
        slug: str,
        summary: str,
        client_name: str,
        challenge: str,
        solution_text: str,
        results: str,
        technologies: list[str],
        featured: bool = False,
    ) -> Project:
        final_slug = slug.strip() or slugify(title)
        if await self._catalog.get_project_by_slug(final_slug) is not None:
            raise SlugConflictError(f"Project slug '{final_slug}' already exists.")
        proj = Project(
            title=title.strip(),
            slug=final_slug,
            summary=summary,
            client_name=client_name,
            challenge=challenge,
            solution_text=solution_text,
            results=results,
            technologies_json=technologies,
            featured=featured,
        )
        self._uow.session.add(proj)
        await self._uow.commit()
        await self._after_mutation()
        await self._uow.session.refresh(proj, attribute_names=["sections"])
        return proj

    async def add_project_section(
        self, *, project_id: int, title: str, content: str, section_type: str = "text"
    ) -> ProjectSection:
        section = ProjectSection(
            project_id=project_id, title=title, content=content, section_type=section_type
        )
        await self._catalog.add_section(section)
        await self._uow.commit()
        return section

    async def create_faq(self, *, question: str, answer: str, order: int = 0) -> FAQ:
        faq = FAQ(question=question.strip(), answer=answer.strip(), order=order)
        self._uow.session.add(faq)
        await self._uow.commit()
        await self._after_mutation()
        return faq

    async def create_skill(self, *, name: str, category: str, proficiency: int = 90) -> TechSkill:
        skill = TechSkill(name=name.strip(), category=category, proficiency=proficiency)
        self._uow.session.add(skill)
        await self._uow.commit()
        return skill

    async def create_testimonial(
        self, *, client_name: str, company: str, quote: str, rating: int = 5
    ) -> Testimonial:
        t = Testimonial(client_name=client_name, company=company, quote=quote, rating=rating)
        self._uow.session.add(t)
        await self._uow.commit()
        return t

    async def create_blog_post(
        self,
        *,
        title: str,
        slug: str,
        excerpt: str,
        content: str,
        tags: list[str],
        is_published: bool = True,
    ) -> BlogPost:
        final_slug = slug.strip() or slugify(title)
        if await self._blog.get_by_slug(final_slug) is not None:
            raise SlugConflictError(f"Blog slug '{final_slug}' already exists.")
        post = BlogPost(
            title=title.strip(),
            slug=final_slug,
            excerpt=excerpt,
            content=content,
            tags_json=tags,
            is_published=is_published,
            published_at=datetime.now(UTC) if is_published else None,
        )
        await self._blog.add(post)
        await self._uow.commit()
        await self._after_mutation()
        return post

    async def add_about_stat(self, *, label: str, value: str) -> AboutStat:
        stat = AboutStat(label=label, value=value)
        self._uow.session.add(stat)
        await self._uow.commit()
        return stat

    async def add_about_block(self, *, title: str, body: str) -> AboutBlock:
        block = AboutBlock(title=title, body=body)
        self._uow.session.add(block)
        await self._uow.commit()
        return block

    async def get_site_settings(self) -> SiteSettings:
        settings = await self._site.get_singleton()
        await self._uow.commit()
        return settings

    async def list_solutions(self) -> list[Solution]:
        return list(await self._catalog.list_solutions(active_only=False))

    async def list_faqs(self) -> list[FAQ]:
        return list(await self._catalog.list_faqs(active_only=False))

    async def list_blog_posts(self) -> list[BlogPost]:
        # shortcut: newest 200 incl. drafts, unpaginated; add paging when the blog outgrows it.
        items, _ = await self._blog.list_posts(published_only=False, limit=200)
        return list(items)

    async def sync_knowledge_now(self) -> int:
        await ensure_ai_enabled(self._uow.session)
        return await self._kb_sync.sync_company_knowledge()
