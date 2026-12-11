"""CMS Public (ETag, maintenance-gated) and Studio CRUD + Knowledge Sync routers."""

import json
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response, status

from app.core.cache import (
    apply_etag_headers,
    build_weak_etag,
    cache_get_or_set_json,
    is_etag_fresh,
    safe_get_namespace_version,
)
from app.core.dependencies import CacheDep
from app.core.rate_limit import RateLimiter
from app.modules.auth_identity.dependencies import AdminPrincipalDep, StaffPrincipalDep
from app.modules.cms.api.schemas import (
    AboutBundleRead,
    AboutUpdateRequest,
    BlogCommentCreate,
    BlogCommentRead,
    BlogPostCreate,
    BlogPostRead,
    EngagementRead,
    FAQCreate,
    FAQRead,
    HomeOverviewRead,
    ProjectCreate,
    ProjectRead,
    SiteSettingsRead,
    SiteSettingsUpdate,
    SolutionCreate,
    SolutionRead,
    SyncResultRead,
    TechSkillRead,
    TestimonialRead,
    WorkflowStepRead,
    YouTubeVideoRead,
)
from app.modules.cms.dependencies import BlogEngagementDep, CmsStudioDep, PublicCmsDep
from app.shared.schemas import Page, PageParams
from app.shared.text_utils import extract_client_ip

router = APIRouter()
public_router = APIRouter(prefix="/cms/public", tags=["CMS Public"])
studio_router = APIRouter(prefix="/cms/studio", tags=["CMS Studio"])

_engagement_limiter = RateLimiter(scope="cms_engagement", max_requests=30, window_seconds=3600)


@public_router.get("/site-config", response_model=SiteSettingsRead, summary="Public site settings")
async def public_site_config(public: PublicCmsDep, cache: CacheDep) -> SiteSettingsRead:
    payload = await cache_get_or_set_json(
        cache,
        public.CACHE_NS,
        "public_site_config",
        lambda: _dump_site_config(public),
        ttl_seconds=300,
    )
    return SiteSettingsRead.model_validate(payload)


async def _dump_site_config(public: PublicCmsDep) -> dict[str, Any]:
    return SiteSettingsRead.model_validate(await public.get_settings_or_fail()).model_dump(
        mode="json"
    )


@public_router.get(
    "/home-overview",
    response_model=HomeOverviewRead,
    summary="Public home overview with ETag caching",
)
async def public_home_overview(
    request: Request, response: Response, public: PublicCmsDep, cache: CacheDep
) -> Response | HomeOverviewRead:
    async def _load_home() -> dict[str, Any]:
        data = await public.get_home_overview()
        return HomeOverviewRead(
            brand_name=str(data["brand_name"]),
            tagline=str(data["tagline"]),
            chat_ai_replies=bool(data["chat_ai_replies"]),
            solutions=[SolutionRead.model_validate(s) for s in data["solutions"]],
            projects=[ProjectRead.model_validate(p) for p in data["projects"]],
            faqs=[FAQRead.model_validate(f) for f in data["faqs"]],
            recent_posts=[BlogPostRead.model_validate(b) for b in data["recent_posts"]],
        ).model_dump(mode="json")

    payload = await cache_get_or_set_json(
        cache,
        public.CACHE_NS,
        "home_overview",
        _load_home,
        ttl_seconds=300,
    )
    dto = HomeOverviewRead.model_validate(payload)
    version = await safe_get_namespace_version(cache, public.CACHE_NS)
    raw = json.dumps(payload).encode("utf-8")
    etag = build_weak_etag(public.CACHE_NS, version, raw)
    if is_etag_fresh(request, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    apply_etag_headers(response, etag)
    return dto


@public_router.get("/solutions", response_model=list[SolutionRead])
async def public_solutions(public: PublicCmsDep, cache: CacheDep) -> list[SolutionRead]:
    async def _load() -> list[dict[str, Any]]:
        return [
            SolutionRead.model_validate(s).model_dump(mode="json")
            for s in await public.list_solutions()
        ]

    rows = await cache_get_or_set_json(
        cache, public.CACHE_NS, "public_solutions", _load, ttl_seconds=300
    )
    return [SolutionRead.model_validate(item) for item in rows]


@public_router.get("/projects", response_model=list[ProjectRead])
async def public_projects(public: PublicCmsDep) -> list[ProjectRead]:
    return [ProjectRead.model_validate(p) for p in await public.list_projects()]


@public_router.get("/projects/{slug}", response_model=ProjectRead)
async def public_project_detail(slug: str, public: PublicCmsDep) -> ProjectRead:
    return ProjectRead.model_validate(await public.get_project(slug))


@public_router.get("/faqs", response_model=list[FAQRead])
async def public_faqs(public: PublicCmsDep, cache: CacheDep) -> list[FAQRead]:
    async def _load() -> list[dict[str, Any]]:
        return [FAQRead.model_validate(f).model_dump(mode="json") for f in await public.list_faqs()]

    rows = await cache_get_or_set_json(
        cache, public.CACHE_NS, "public_faqs", _load, ttl_seconds=300
    )
    return [FAQRead.model_validate(item) for item in rows]


@public_router.get("/skills", response_model=list[TechSkillRead])
async def public_skills(public: PublicCmsDep) -> list[TechSkillRead]:
    return [TechSkillRead.model_validate(s) for s in await public.list_skills()]


@public_router.get("/testimonials", response_model=list[TestimonialRead])
async def public_testimonials(public: PublicCmsDep) -> list[TestimonialRead]:
    return [TestimonialRead.model_validate(t) for t in await public.list_testimonials()]


@public_router.get("/videos", response_model=list[YouTubeVideoRead])
async def public_videos(public: PublicCmsDep) -> list[YouTubeVideoRead]:
    return [YouTubeVideoRead.model_validate(v) for v in await public.list_videos()]


@public_router.get("/workflow-steps", response_model=list[WorkflowStepRead])
async def public_workflow_steps(public: PublicCmsDep) -> list[WorkflowStepRead]:
    return [WorkflowStepRead.model_validate(w) for w in await public.list_workflow_steps()]


@public_router.get("/about", response_model=AboutBundleRead)
async def public_about(public: PublicCmsDep) -> AboutBundleRead:
    return AboutBundleRead.model_validate(await public.get_about_bundle(), from_attributes=True)


@public_router.get("/blog", response_model=Page[BlogPostRead])
async def public_blog_list(
    public: PublicCmsDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[BlogPostRead]:
    res = await public.list_blog_posts(PageParams(page=page, page_size=page_size))
    return Page(
        items=[BlogPostRead.model_validate(p) for p in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@public_router.get("/blog/{slug}", response_model=BlogPostRead)
async def public_blog_detail(slug: str, public: PublicCmsDep) -> BlogPostRead:
    return BlogPostRead.model_validate(await public.read_blog_post(slug))


@public_router.get("/blog/{slug}/engagement", response_model=EngagementRead)
async def blog_engagement(
    slug: str, public: PublicCmsDep, eng: BlogEngagementDep
) -> EngagementRead:
    await public.get_settings_or_fail(toggle_field="api_blog_enabled")
    return EngagementRead.model_validate(await eng.get_engagement(slug), from_attributes=True)


@public_router.post("/blog/{slug}/like")
async def like_blog_post(
    slug: str, request: Request, cache: CacheDep, public: PublicCmsDep, eng: BlogEngagementDep
) -> dict[str, object]:
    await public.get_settings_or_fail(toggle_field="api_blog_enabled")
    await _engagement_limiter.enforce(request, cache)
    ip = extract_client_ip(request.headers, request.client.host if request.client else "unknown")
    return await eng.toggle_like(slug=slug, client_ip=ip)


@public_router.post(
    "/blog/{slug}/comments",
    response_model=BlogCommentRead,
    status_code=status.HTTP_201_CREATED,
)
async def comment_on_blog(
    slug: str,
    payload: BlogCommentCreate,
    request: Request,
    cache: CacheDep,
    public: PublicCmsDep,
    eng: BlogEngagementDep,
) -> BlogCommentRead:
    await public.get_settings_or_fail(toggle_field="api_blog_enabled")
    await _engagement_limiter.enforce(request, cache)
    ip = extract_client_ip(request.headers, request.client.host if request.client else "unknown")
    created = await eng.post_comment(
        slug=slug, author_name=payload.author_name, body=payload.body, client_ip=ip
    )
    return BlogCommentRead.model_validate(created)


# ---------------- Studio Admin/Staff Routes ----------------


@studio_router.get("/settings", response_model=SiteSettingsRead)
async def studio_get_settings(
    _staff: StaffPrincipalDep, studio: CmsStudioDep, cache: CacheDep
) -> SiteSettingsRead:
    """Unlike /public/site-config this works during maintenance, so admins can turn it off."""

    async def _load() -> dict[str, Any]:
        return SiteSettingsRead.model_validate(await studio.get_site_settings()).model_dump(
            mode="json"
        )

    payload = await cache_get_or_set_json(
        cache, "cms_public", "studio_settings", _load, ttl_seconds=300
    )
    return SiteSettingsRead.model_validate(payload)


@studio_router.get("/solutions", response_model=list[SolutionRead])
async def studio_list_solutions(
    _staff: StaffPrincipalDep, studio: CmsStudioDep, cache: CacheDep
) -> list[SolutionRead]:
    async def _load() -> list[dict[str, Any]]:
        return [
            SolutionRead.model_validate(s).model_dump(mode="json")
            for s in await studio.list_solutions()
        ]

    rows = await cache_get_or_set_json(
        cache, "cms_public", "studio_solutions", _load, ttl_seconds=300
    )
    return [SolutionRead.model_validate(item) for item in rows]


@studio_router.get("/faqs", response_model=list[FAQRead])
async def studio_list_faqs(
    _staff: StaffPrincipalDep, studio: CmsStudioDep, cache: CacheDep
) -> list[FAQRead]:
    async def _load() -> list[dict[str, Any]]:
        return [FAQRead.model_validate(f).model_dump(mode="json") for f in await studio.list_faqs()]

    rows = await cache_get_or_set_json(cache, "cms_public", "studio_faqs", _load, ttl_seconds=300)
    return [FAQRead.model_validate(item) for item in rows]


@studio_router.get("/blog", response_model=list[BlogPostRead])
async def studio_list_blog(
    _staff: StaffPrincipalDep, studio: CmsStudioDep, cache: CacheDep
) -> list[BlogPostRead]:
    async def _load() -> list[dict[str, Any]]:
        return [
            BlogPostRead.model_validate(p).model_dump(mode="json")
            for p in await studio.list_blog_posts()
        ]

    rows = await cache_get_or_set_json(cache, "cms_public", "studio_blog", _load, ttl_seconds=300)
    return [BlogPostRead.model_validate(item) for item in rows]


@studio_router.put("/settings", response_model=SiteSettingsRead)
async def studio_update_settings(
    payload: SiteSettingsUpdate, _admin: AdminPrincipalDep, studio: CmsStudioDep
) -> SiteSettingsRead:
    updated = await studio.update_site_settings(payload.model_dump(exclude_none=True))
    return SiteSettingsRead.model_validate(updated)


@studio_router.put("/about")
async def studio_update_about(
    payload: AboutUpdateRequest, _admin: AdminPrincipalDep, studio: CmsStudioDep
) -> dict[str, Any]:
    return await studio.update_about_profile(
        headline=payload.headline, bio=payload.bio, mission=payload.mission
    )


@studio_router.post("/solutions", response_model=SolutionRead, status_code=status.HTTP_201_CREATED)
async def studio_create_solution(
    payload: SolutionCreate, _staff: StaffPrincipalDep, studio: CmsStudioDep
) -> SolutionRead:
    sol = await studio.create_solution(
        title=payload.title,
        slug=payload.slug,
        summary=payload.summary,
        description=payload.description,
        tech_stack=payload.tech_stack,
    )
    return SolutionRead.model_validate(sol)


@studio_router.post("/projects", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
async def studio_create_project(
    payload: ProjectCreate, _staff: StaffPrincipalDep, studio: CmsStudioDep
) -> ProjectRead:
    proj = await studio.create_project(
        title=payload.title,
        slug=payload.slug,
        summary=payload.summary,
        client_name=payload.client_name,
        challenge=payload.challenge,
        solution_text=payload.solution_text,
        results=payload.results,
        technologies=payload.technologies,
        featured=payload.featured,
    )
    return ProjectRead.model_validate(proj)


@studio_router.post("/faqs", response_model=FAQRead, status_code=status.HTTP_201_CREATED)
async def studio_create_faq(
    payload: FAQCreate, _staff: StaffPrincipalDep, studio: CmsStudioDep
) -> FAQRead:
    return FAQRead.model_validate(
        await studio.create_faq(
            question=payload.question, answer=payload.answer, order=payload.order
        )
    )


@studio_router.post("/blog", response_model=BlogPostRead, status_code=status.HTTP_201_CREATED)
async def studio_create_blog(
    payload: BlogPostCreate, _staff: StaffPrincipalDep, studio: CmsStudioDep
) -> BlogPostRead:
    post = await studio.create_blog_post(
        title=payload.title,
        slug=payload.slug,
        excerpt=payload.excerpt,
        content=payload.content,
        tags=payload.tags,
        is_published=payload.is_published,
    )
    return BlogPostRead.model_validate(post)


@studio_router.post("/sync-knowledge", response_model=SyncResultRead)
async def studio_sync_knowledge(_staff: StaffPrincipalDep, studio: CmsStudioDep) -> SyncResultRead:
    """Explicitly sync all CMS data into AI's 'company-public' SQLite knowledge base."""
    return SyncResultRead(documents_synced=await studio.sync_knowledge_now())


router.include_router(public_router)
router.include_router(studio_router)
