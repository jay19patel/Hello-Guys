"""FastAPI Depends() wiring for CMS."""

from typing import Annotated

from fastapi import Depends

from app.core.dependencies import CacheDep, SettingsDep, UnitOfWorkDep
from app.modules.cms.repositories.cms_repository import (
    AboutRepository,
    BlogRepository,
    CatalogRepository,
    SiteSettingsRepository,
)
from app.modules.cms.services.cms_service import (
    BlogEngagementService,
    CmsStudioService,
    PublicCmsService,
)
from app.modules.cms.services.knowledge_sync import CmsKnowledgeSyncService


def get_cms_knowledge_sync(uow: UnitOfWorkDep) -> CmsKnowledgeSyncService:
    return CmsKnowledgeSyncService(
        uow=uow,
        session=uow.session,
        site_repo=SiteSettingsRepository(uow.session),
        about_repo=AboutRepository(uow.session),
        catalog_repo=CatalogRepository(uow.session),
        blog_repo=BlogRepository(uow.session),
    )


def get_public_cms_service(uow: UnitOfWorkDep, cache: CacheDep) -> PublicCmsService:
    return PublicCmsService(
        uow=uow,
        site_repo=SiteSettingsRepository(uow.session),
        about_repo=AboutRepository(uow.session),
        catalog_repo=CatalogRepository(uow.session),
        blog_repo=BlogRepository(uow.session),
        cache=cache,
    )


def get_blog_engagement_service(uow: UnitOfWorkDep, settings: SettingsDep) -> BlogEngagementService:
    return BlogEngagementService(
        uow=uow,
        blog_repo=BlogRepository(uow.session),
        salt=settings.jwt_secret_key,
    )


def get_cms_studio_service(
    uow: UnitOfWorkDep,
    cache: CacheDep,
    kb_sync: Annotated[CmsKnowledgeSyncService, Depends(get_cms_knowledge_sync)],
) -> CmsStudioService:
    return CmsStudioService(
        uow=uow,
        site_repo=SiteSettingsRepository(uow.session),
        about_repo=AboutRepository(uow.session),
        catalog_repo=CatalogRepository(uow.session),
        blog_repo=BlogRepository(uow.session),
        cache=cache,
        knowledge_sync=kb_sync,
    )


PublicCmsDep = Annotated[PublicCmsService, Depends(get_public_cms_service)]
BlogEngagementDep = Annotated[BlogEngagementService, Depends(get_blog_engagement_service)]
CmsStudioDep = Annotated[CmsStudioService, Depends(get_cms_studio_service)]
