"""Segregated repository interfaces (ISP) and SQLAlchemy 2.0 async base."""

from collections.abc import Sequence
from typing import Any, Generic, Protocol, TypeVar, runtime_checkable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import Base

ModelT = TypeVar("ModelT", bound=Base)
ModelT_co = TypeVar("ModelT_co", bound=Base, covariant=True)
IdT = TypeVar("IdT")
IdT_contra = TypeVar("IdT_contra", contravariant=True)


@runtime_checkable
class ReadableRepository(Protocol[ModelT_co, IdT_contra]):
    """Read-only repository contract adhering to Interface Segregation."""

    async def get_by_id(self, entity_id: IdT_contra) -> ModelT_co | None:
        """Fetch an entity by primary key or return None."""
        ...

    async def list(self, *, offset: int = 0, limit: int = 20) -> Sequence[ModelT_co]:
        """List entities with offset pagination."""
        ...

    async def count(self) -> int:
        """Return total count of records."""
        ...


@runtime_checkable
class WritableRepository(Protocol[ModelT]):
    """Mutation repository contract adhering to Interface Segregation."""

    async def add(self, entity: ModelT) -> ModelT:
        """Stage a new entity and flush it to generate database defaults."""
        ...

    async def delete(self, entity: ModelT) -> None:
        """Delete an existing entity."""
        ...


class SQLAlchemyRepository(Generic[ModelT, IdT]):
    """Generic async SQLAlchemy repository implementing Readable and Writable protocols."""

    model: type[ModelT]

    def __init__(self, session: AsyncSession, model: type[ModelT] | None = None) -> None:
        self._session = session
        if model is not None:
            self.model = model

    async def get_by_id(self, entity_id: IdT) -> ModelT | None:
        return await self._session.get(self.model, entity_id)

    async def list(self, *, offset: int = 0, limit: int = 20) -> Sequence[ModelT]:
        stmt = select(self.model).offset(offset).limit(limit)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def count(self) -> int:
        pk_cols = list(self.model.__table__.primary_key)
        count_target: Any = pk_cols[0] if pk_cols else self.model
        stmt = select(func.count(count_target))
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def add(self, entity: ModelT) -> ModelT:
        self._session.add(entity)
        await self._session.flush()
        return entity

    async def save(self, entity: ModelT) -> ModelT:
        """Merge/flush changes on an entity inside the active unit of work."""
        merged = await self._session.merge(entity)
        await self._session.flush()
        return merged

    async def delete(self, entity: ModelT) -> None:
        await self._session.delete(entity)
        await self._session.flush()
