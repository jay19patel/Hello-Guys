"""Async SQLAlchemy repositories for User and RefreshToken."""

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.auth_identity.models.user import RefreshToken, User


class UserRepository(SQLAlchemyRepository[User, int]):
    """Data access operations for platform users."""

    model = User

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, User)

    async def get_by_google_sub(self, google_sub: str) -> User | None:
        res = await self._session.execute(select(User).where(User.google_sub == google_sub))
        return res.scalar_one_or_none()

    async def list_by_email(self, email: str) -> Sequence[User]:
        """People (not bots) with this email, ignoring case."""
        stmt = select(User).where(
            func.lower(User.email) == email.strip().lower(), User.is_system_bot.is_(False)
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def list_team_users(self, *, offset: int = 0, limit: int = 50) -> Sequence[User]:
        stmt = (
            select(User)
            .where(User.is_system_bot.is_(False))
            .order_by(User.id.asc())
            .offset(offset)
            .limit(limit)
        )
        res = await self._session.execute(stmt)
        return res.scalars().all()

    async def count_team_users(self) -> int:
        stmt = select(func.count(User.id)).where(User.is_system_bot.is_(False))
        return int((await self._session.execute(stmt)).scalar_one())


class RefreshTokenRepository(SQLAlchemyRepository[RefreshToken, int]):
    """Data access operations for hashed refresh tokens."""

    model = RefreshToken

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, RefreshToken)

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        res = await self._session.execute(stmt)
        return res.scalar_one_or_none()

    async def revoke_all_for_user(self, user_id: int) -> None:
        now = datetime.now(UTC)
        stmt = (
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.expires_at > now)
            # Expire, not just revoke: just-rotated tokens must lose their reuse grace too.
            .values(revoked_at=func.coalesce(RefreshToken.revoked_at, now), expires_at=now)
            .execution_options(synchronize_session=False)
        )
        await self._session.execute(stmt)
