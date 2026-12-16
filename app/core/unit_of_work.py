"""Unit of Work abstraction and async SQLAlchemy 2.0 implementation."""

from abc import ABC, abstractmethod
from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class AbstractUnitOfWork(ABC):
    """Defines atomic transaction boundaries independent of persistence driver."""

    @abstractmethod
    async def __aenter__(self) -> Self:
        """Enter transaction scope."""

    @abstractmethod
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Exit transaction scope, rolling back on errors."""

    @abstractmethod
    async def commit(self) -> None:
        """Persist all changes staged in this unit of work."""

    @abstractmethod
    async def rollback(self) -> None:
        """Discard uncommitted changes in this unit of work."""


class SQLAlchemyUnitOfWork(AbstractUnitOfWork):
    """Async SQLAlchemy unit of work managing a single request/job AsyncSession."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    @property
    def session(self) -> AsyncSession:
        """Return active AsyncSession; raises if accessed outside context."""
        if self._session is None:
            raise RuntimeError("UnitOfWork session accessed outside 'async with' block.")
        return self._session

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None and self._session.in_transaction():
                await self._session.rollback()
        finally:
            await self._session.close()
            self._session = None

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()
