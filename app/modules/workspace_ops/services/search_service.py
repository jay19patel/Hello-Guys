"""Federated Cmd+K search and Portal summary aggregation using registered module ports."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.core.permissions import AuthenticatedPrincipal


@dataclass(frozen=True, slots=True)
class SearchHit:
    """Single item returned by Cmd+K federated search."""

    module: str
    entity_type: str
    entity_id: str
    title: str
    subtitle: str
    url: str


@runtime_checkable
class SearchableProvider(Protocol):
    """Port implemented by CRM, AI, etc. to expose federated Cmd+K hits."""

    module_name: str

    async def search(
        self, query: str, principal: AuthenticatedPrincipal, *, limit: int = 5
    ) -> list[SearchHit]: ...


@runtime_checkable
class PortalMetricProvider(Protocol):
    """Port exposing live dashboard counters to Hub Portal."""

    module_name: str

    async def metrics(self, principal: AuthenticatedPrincipal) -> dict[str, int]: ...


class QuickSearchService:
    """Aggregates search hits across registered module SearchableProviders."""

    def __init__(self, providers: dict[str, SearchableProvider]) -> None:
        self._providers = providers

    async def search(
        self, query: str, principal: AuthenticatedPrincipal, *, limit_per_module: int = 5
    ) -> list[SearchHit]:
        clean = query.strip()
        if not clean:
            return []
        hits: list[SearchHit] = []
        for provider in self._providers.values():
            hits.extend(await provider.search(clean, principal, limit=limit_per_module))
        return hits


class PortalOverviewService:
    """Aggregates summary metrics across active workspace modules."""

    def __init__(self, metric_providers: dict[str, PortalMetricProvider]) -> None:
        self._providers = metric_providers

    async def get_overview(self, principal: AuthenticatedPrincipal) -> dict[str, dict[str, int]]:
        overview: dict[str, dict[str, int]] = {}
        for name, provider in self._providers.items():
            overview[name] = await provider.metrics(principal)
        return overview
