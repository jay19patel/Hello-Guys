"""Syncs CMS portfolio, FAQs, solutions, blog posts, and about info into AI KnowledgeBase."""

import hashlib
from typing import Protocol, runtime_checkable

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.cms.repositories.cms_repository import (
    AboutRepository,
    BlogRepository,
    CatalogRepository,
    SiteSettingsRepository,
)
from app.modules.hello_guy_ai.models.ai_models import Document, KnowledgeBase


@runtime_checkable
class KnowledgeSyncPort(Protocol):
    """Port triggered whenever CMS content changes to refresh company-public RAG index."""

    async def sync_company_knowledge(self) -> int: ...


def _chunk_text(text: str, *, chunk_size: int = 800, overlap: int = 100) -> list[str]:
    clean = text.strip()
    if not clean:
        return []
    chunks: list[str] = []
    pos = 0
    while pos < len(clean):
        end = min(len(clean), pos + chunk_size)
        chunks.append(clean[pos:end])
        if end == len(clean):
            break
        pos = max(pos + 1, end - overlap)
    return chunks


class CmsKnowledgeSyncService:
    """Builds clean markdown documents in the 'company-public' KB directly inside SQLite."""

    KB_SLUG = "company-public"

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        session: AsyncSession,
        site_repo: SiteSettingsRepository,
        about_repo: AboutRepository,
        catalog_repo: CatalogRepository,
        blog_repo: BlogRepository,
    ) -> None:
        self._uow = uow
        self._session = session
        self._site = site_repo
        self._about = about_repo
        self._catalog = catalog_repo
        self._blog = blog_repo

    async def sync_company_knowledge(self) -> int:
        """Rebuild all 'company-public' documents from live CMS records."""
        kb = (
            await self._session.execute(
                select(KnowledgeBase).where(KnowledgeBase.slug == self.KB_SLUG)
            )
        ).scalar_one_or_none()
        if kb is None:
            kb = KnowledgeBase(
                slug=self.KB_SLUG,
                name="Company Public Knowledge Base",
                description="Auto-synced solutions, projects, FAQs, blog posts, and agency info.",
                enabled=True,
            )
            self._session.add(kb)
            await self._session.flush()

        await self._session.execute(delete(Document).where(Document.knowledge_base_id == kb.id))

        docs_to_insert: list[tuple[str, str]] = []

        settings = await self._site.get_singleton()
        docs_to_insert.append(
            (
                f"Company Info: {settings.brand_name}",
                f"Brand: {settings.brand_name}\nTagline: {settings.tagline}\n"
                f"Contact Email: {settings.contact_email}\nPhone: {settings.phone_no_placeholder}",
            )
        )

        about = await self._about.get_profile()
        if about.headline or about.bio:
            docs_to_insert.append(
                (
                    "About Agency",
                    f"{about.headline}\n{about.bio}\nMission: {about.mission}",
                )
            )

        for sol in await self._catalog.list_solutions(active_only=True):
            stack = ", ".join(sol.tech_stack_json)
            docs_to_insert.append(
                (
                    f"Solution: {sol.title}",
                    f"Solution: {sol.title}\nSummary: {sol.summary}\n"
                    f"Details: {sol.description}\nTech Stack: {stack}",
                )
            )

        for proj in await self._catalog.list_projects(active_only=True):
            tech = ", ".join(proj.technologies_json)
            docs_to_insert.append(
                (
                    f"Project Case Study: {proj.title}",
                    f"Project: {proj.title} (Client: {proj.client_name})\n"
                    f"Summary: {proj.summary}\nChallenge: {proj.challenge}\n"
                    f"Solution: {proj.solution_text}\nResults: {proj.results}\nTech: {tech}",
                )
            )

        for faq in await self._catalog.list_faqs(active_only=True):
            docs_to_insert.append((f"FAQ: {faq.question}", f"Q: {faq.question}\nA: {faq.answer}"))

        posts, _ = await self._blog.list_posts(published_only=True, limit=100)
        for post in posts:
            docs_to_insert.append(
                (
                    f"Blog: {post.title}",
                    f"{post.title}\n{post.excerpt}\n{post.content}",
                )
            )

        for title, body in docs_to_insert:
            clean_body = body.strip()
            if not clean_body:
                continue
            self._session.add(
                Document(
                    knowledge_base_id=kb.id,
                    title=title[:240],
                    content=clean_body,
                    chunks_json=_chunk_text(clean_body),
                    content_hash=hashlib.sha256(clean_body.encode("utf-8")).hexdigest(),
                )
            )

        await self._uow.commit()
        return len(docs_to_insert)
