"""Async in-process domain EventBus replacing implicit Django signals."""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol, TypeVar, runtime_checkable
from uuid import uuid4

import structlog

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, kw_only=True)
class DomainEvent:
    """Immutable base class for all cross-module domain events."""

    event_id: str = field(default_factory=lambda: uuid4().hex)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    correlation_id: str | None = None

    @property
    def event_name(self) -> str:
        return type(self).__name__


EventT = TypeVar("EventT", bound=DomainEvent)
AsyncEventHandler = Callable[[Any], Awaitable[None]]


@runtime_checkable
class EventBus(Protocol):
    """Publish/subscribe contract decoupling modules from concrete handlers."""

    def subscribe(
        self, event_type: type[EventT], handler: Callable[[EventT], Awaitable[None]]
    ) -> None:
        """Register an async subscriber for a domain event class."""
        ...

    async def publish(self, event: DomainEvent, *, raise_errors: bool = False) -> None:
        """Deliver event to subscribers; raise_errors re-raises the first handler failure."""
        ...


class InProcessEventBus:
    """Default async EventBus executing registered subscribers cleanly with logging."""

    def __init__(self) -> None:
        self._subscribers: dict[type[DomainEvent], list[AsyncEventHandler]] = defaultdict(list)

    def subscribe(
        self, event_type: type[EventT], handler: Callable[[EventT], Awaitable[None]]
    ) -> None:
        self._subscribers[event_type].append(handler)

    async def publish(self, event: DomainEvent, *, raise_errors: bool = False) -> None:
        handlers = self._subscribers.get(type(event), [])
        if not handlers:
            return
        results = await asyncio.gather(*(h(event) for h in handlers), return_exceptions=True)
        for result in results:
            if isinstance(result, Exception):
                logger.exception(
                    "domain_event_handler_failed",
                    event_name=event.event_name,
                    event_id=event.event_id,
                    error=str(result),
                )
        if raise_errors:
            failure = next((r for r in results if isinstance(r, Exception)), None)
            if failure is not None:
                raise failure
