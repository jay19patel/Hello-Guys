"""Shared Pydantic v2 response and pagination schemas."""

from math import ceil
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.shared.constants import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE

T = TypeVar("T")


class ErrorDetail(BaseModel):
    """Normalized machine- and human-readable error body."""

    code: str
    message: str
    details: dict[str, Any] | list[Any] | None = None
    request_id: str | None = None


class ErrorResponse(BaseModel):
    """Standardized error JSON envelope returned by exception handlers."""

    error: ErrorDetail


class PageParams(BaseModel):
    """Validated query parameters for paginated endpoints."""

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


class Page(BaseModel, Generic[T]):
    """Generic paginated collection response."""

    model_config = ConfigDict(from_attributes=True, arbitrary_types_allowed=True)

    items: list[T]
    total: int
    page: int
    page_size: int
    total_pages: int

    @classmethod
    def build(cls, items: list[T], total: int, params: PageParams) -> "Page[T]":
        pages = ceil(total / params.page_size) if total > 0 else 0
        return cls(
            items=items,
            total=total,
            page=params.page,
            page_size=params.page_size,
            total_pages=pages,
        )


class AckResponse(BaseModel):
    """Simple confirmation envelope for action endpoints."""

    ok: bool = True
    message: str = "ok"
