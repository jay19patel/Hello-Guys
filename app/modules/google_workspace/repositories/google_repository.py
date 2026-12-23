"""GoogleAccount and GoogleFile repositories."""

from collections.abc import Sequence

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.google_workspace.models.google_account import (
    GoogleAccount,
    GoogleFile,
    GoogleUserAccount,
)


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

    async def get_for_user(self, user_id: int) -> GoogleUserAccount:
        acct = await self._session.get(GoogleUserAccount, user_id)
        if acct is None:
            acct = GoogleUserAccount(user_id=user_id)
            self._session.add(acct)
            await self._session.flush()
        return acct


class GoogleFileRepository(SQLAlchemyRepository[GoogleFile, int]):
    """Google Drive / Sheet index repository."""

    model = GoogleFile

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, GoogleFile)

    async def get_by_google_id(self, google_id: str) -> GoogleFile | None:
        stmt = select(GoogleFile).where(GoogleFile.google_id == google_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_app_folder(self, key: str, *, owner_user_id: int | None) -> GoogleFile | None:
        stmt = select(GoogleFile).where(
            GoogleFile.kind == "app_folder",
            GoogleFile.owner_user_id == owner_user_id,
            GoogleFile.metadata_json["key"].as_string() == key,
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def get_customer_folder(
        self, customer_id: int, *, owner_user_id: int | None
    ) -> GoogleFile | None:
        stmt = (
            select(GoogleFile)
            .where(
                GoogleFile.customer_id == customer_id,
                GoogleFile.kind == "folder",
                GoogleFile.owner_user_id.is_(None)
                if owner_user_id is None
                else GoogleFile.owner_user_id == owner_user_id,
            )
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_files(
        self,
        *,
        owner_user_id: int | None,
        customer_id: int | None = None,
        kind: str | None = None,
        limit: int = 50,
    ) -> Sequence[GoogleFile]:
        """Files in this person's Drive plus the shared business ones."""
        stmt = select(GoogleFile).where(
            or_(GoogleFile.owner_user_id.is_(None), GoogleFile.owner_user_id == owner_user_id),
            GoogleFile.kind != "app_folder",
        )
        if customer_id is not None:
            stmt = stmt.where(GoogleFile.customer_id == customer_id)
        if kind:
            stmt = stmt.where(GoogleFile.kind == kind)
        stmt = stmt.order_by(GoogleFile.created_at.desc()).limit(limit)
        return (await self._session.execute(stmt)).scalars().all()
