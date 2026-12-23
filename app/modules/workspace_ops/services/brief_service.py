"""Brief service & BriefTargetResolver protocol replacing ContentType magic."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol, runtime_checkable

from app.core.base_service import BaseService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.workspace_ops.exceptions import BriefNotFoundError
from app.modules.workspace_ops.models.brief import Brief, BriefCategory
from app.modules.workspace_ops.repositories.brief_repository import (
    BriefCategoryRepository,
    BriefRepository,
)
from app.modules.workspace_ops.services.followup_service import local_tz
from app.shared.schemas import Page, PageParams


@dataclass(frozen=True, slots=True)
class BriefTargetContext:
    """Normalized summary data supplied by a module's BriefTargetResolver."""

    label: str
    url: str
    summary: str
    key_points: list[str]
    metrics: dict[str, Any]


@runtime_checkable
class BriefTargetResolver(Protocol):
    """Port implemented by CRM/other modules to generate briefs cleanly via DIP."""

    target_type: str

    async def resolve_context(self, target_id: str) -> BriefTargetContext | None: ...


class BriefService(BaseService):
    """Creates, generates, updates, and queries operational briefs."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        briefs: BriefRepository,
        categories: BriefCategoryRepository,
        resolvers: dict[str, BriefTargetResolver] | None = None,
    ) -> None:
        self._uow = uow
        self._repo = briefs
        self._categories = categories
        self._resolvers = resolvers or {}

    async def create_category(
        self, *, name: str, slug: str, icon: str, color: str, created_by_id: int | None
    ) -> BriefCategory:
        cat = BriefCategory(
            name=name.strip(),
            slug=slug.strip(),
            icon=icon,
            color=color,
            created_by_id=created_by_id,
        )
        await self._categories.add(cat)
        await self._uow.commit()
        return cat

    async def generate_brief(
        self,
        *,
        title: str,
        target_type: str = "",
        target_id: str = "",
        app_scope: str = "workspace",
        source: str = "auto",
        summary: str = "",
        key_points: list[str] | None = None,
        next_plan: list[dict[str, Any]] | None = None,
        for_user_id: int | None = None,
        created_by_id: int | None = None,
        commit: bool = True,
    ) -> Brief:
        label = ""
        url = ""
        resolved_summary = summary
        resolved_points = list(key_points or [])
        resolved_metrics: dict[str, Any] = {}

        resolver = self._resolvers.get(target_type)
        if resolver is not None and target_id:
            ctx = await resolver.resolve_context(target_id)
            if ctx is not None:
                label = ctx.label
                url = ctx.url
                resolved_summary = resolved_summary or ctx.summary
                if not resolved_points:
                    resolved_points = ctx.key_points
                resolved_metrics = ctx.metrics

        brief = Brief(
            title=title.strip()[:240],
            source=source,
            app_scope=app_scope,
            target_type=target_type,
            target_id=target_id,
            target_label=label,
            target_url=url,
            summary=resolved_summary,
            key_points_json=resolved_points,
            next_plan_json=list(next_plan or []),
            metrics_json=resolved_metrics,
            brief_date=datetime.now(local_tz()).date(),  # IST day, not UTC
            for_user_id=for_user_id,
            created_by_id=created_by_id,
        )
        await self._repo.add(brief)
        if commit:
            await self._uow.commit()
        return brief

    async def get_brief(self, brief_id: int) -> Brief:
        brief = await self._repo.get_by_id(brief_id)
        if brief is None:
            raise BriefNotFoundError(f"Brief {brief_id} not found.")
        return brief

    async def list_briefs(
        self,
        *,
        status: str | None = None,
        target_type: str | None = None,
        params: PageParams,
    ) -> Page[Brief]:
        items, total = await self._repo.list_filtered(
            status=status,
            target_type=target_type,
            offset=params.offset,
            limit=params.page_size,
        )
        return self.paginate(list(items), total, params)

    async def update_brief(
        self,
        brief_id: int,
        *,
        status: str | None = None,
        is_pinned: bool | None = None,
        notes: str | None = None,
    ) -> Brief:
        brief = await self.get_brief(brief_id)
        if status is not None:
            brief.status = status
        if is_pinned is not None:
            brief.is_pinned = is_pinned
        if notes is not None:
            brief.notes = notes
        await self._uow.commit()
        return brief

    @staticmethod
    def today_date() -> date:
        return datetime.now(UTC).date()
