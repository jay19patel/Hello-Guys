"""GoogleAccount and GoogleFile repositories."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.google_workspace.models.google_account import GoogleAccount, GoogleFile


class GoogleAccountRepository(SQLAlchemyRepository[GoogleAccount, int]):
    """Singleton GoogleAccount repository."""

    model = GoogleAccount

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, GoogleAccount)

    async def get_singleton(self) -> GoogleAccount:
        acct = await self.get_by_id(1)
        if acct is None:
            acct = GoogleAccount(id=1)
            await self.add(acct)
        return acct


class GoogleFileRepository(SQLAlchemyRepository[GoogleFile, int]):
    """Google Drive / Sheet index repository."""

    model = GoogleFile

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, GoogleFile)

    async def get_by_google_id(self, google_id: str) -> GoogleFile | None:
        stmt = select(GoogleFile).where(GoogleFile.google_id == google_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_customer_folder(self, customer_id: int) -> GoogleFile | None:
        stmt = (
            select(GoogleFile)
            .where(GoogleFile.customer_id == customer_id, GoogleFile.kind == "folder")
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_files(
        self, *, customer_id: int | None = None, kind: str | None = None, limit: int = 50
    ) -> Sequence[GoogleFile]:
        stmt = select(GoogleFile)
        if customer_id is not None:
            stmt = stmt.where(GoogleFile.customer_id == customer_id)
        if kind:
            stmt = stmt.where(GoogleFile.kind == kind)
        stmt = stmt.order_by(GoogleFile.created_at.desc()).limit(limit)
        return (await self._session.execute(stmt)).scalars().all()
