"""Shared BaseService abstraction for application-layer orchestration."""

from collections.abc import Sequence
from typing import TypeVar

from app.shared.schemas import Page, PageParams

ItemT = TypeVar("ItemT")


class BaseService:
    """Base class providing common helpers for application services."""

    @staticmethod
    def paginate(items: Sequence[ItemT], total: int, params: PageParams) -> Page[ItemT]:
        """Build a standardized Page DTO from service query results."""
        return Page.build(items=list(items), total=total, params=params)
