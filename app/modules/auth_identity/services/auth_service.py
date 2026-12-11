"""Authentication, JWT rotation, and RBAC team management service."""

from datetime import UTC, datetime, timedelta

from app.core.base_service import BaseService
from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.permissions import UserRole
from app.core.security import PasswordHasherProtocol, PyJWTProvider
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.api.schemas import (
    TokenPairRead,
    UserCreate,
    UserUpdate,
)
from app.modules.auth_identity.exceptions import (
    InactiveUserError,
    InvalidCredentialsError,
    UsernameAlreadyExistsError,
)
from app.modules.auth_identity.models.user import RefreshToken, User
from app.modules.auth_identity.repositories.user_repository import (
    RefreshTokenRepository,
    UserRepository,
)
from app.shared.schemas import Page, PageParams


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize naive SQLite datetimes cleanly to UTC."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


class AuthService(BaseService):
    """Handles user credentials, JWT issuance/rotation, and role governance."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        users: UserRepository,
        tokens: RefreshTokenRepository,
        hasher: PasswordHasherProtocol,
        jwt_provider: PyJWTProvider,
        refresh_ttl_days: int = 14,
    ) -> None:
        self._uow = uow
        self._users = users
        self._tokens = tokens
        self._hasher = hasher
        self._jwt = jwt_provider
        self._refresh_ttl = timedelta(days=refresh_ttl_days)

    async def create_user(self, payload: UserCreate, *, commit: bool = True) -> User:
        """Create a new user account with Argon2id password hash."""
        existing = await self._users.get_by_username(payload.username, case_insensitive=True)
        if existing is not None:
            raise UsernameAlreadyExistsError(f"Username '{payload.username}' is already taken.")

        user = User(
            username=payload.username.strip(),
            email=payload.email.strip(),
            full_name=payload.full_name.strip(),
            hashed_password=self._hasher.hash(payload.password),
            role=payload.role.value,
            timezone=payload.timezone,
            is_active=True,
            is_system_bot=payload.role == UserRole.SYSTEM_BOT,
        )
        await self._users.add(user)
        if commit:
            await self._uow.commit()
        return user

    async def authenticate(self, *, username: str, password: str) -> TokenPairRead:
        """Verify user credentials, upgrade PBKDF2 hashes on login, and issue token pair."""
        user = await self._users.get_by_username(username)
        if user is None or user.is_system_bot:
            raise InvalidCredentialsError("Invalid username or password.")

        valid, upgraded_hash = self._hasher.verify_and_check_rehash(password, user.hashed_password)
        if not valid:
            raise InvalidCredentialsError("Invalid username or password.")
        if not user.is_active:
            raise InactiveUserError("User account is disabled.")

        if upgraded_hash is not None:
            user.hashed_password = upgraded_hash
            await self._users.save(user)

        pair = await self._issue_token_pair(user)
        await self._uow.commit()
        return pair

    async def refresh(self, raw_refresh_token: str) -> TokenPairRead:
        """Rotate an active refresh token; revokes all user sessions on token reuse."""
        digest = self._jwt.hash_refresh_token(raw_refresh_token)
        stored = await self._tokens.get_by_hash(digest)
        if stored is None:
            raise InvalidCredentialsError("Invalid refresh token.")

        if stored.revoked_at is not None:
            # Refresh token reuse detected: revoke user's active session chain.
            await self._tokens.revoke_all_for_user(stored.user_id)
            await self._uow.commit()
            raise InvalidCredentialsError("Refresh token was already revoked.")

        if _ensure_utc(stored.expires_at) <= datetime.now(UTC):
            raise InvalidCredentialsError("Refresh token has expired.")

        user = await self._users.get_by_id(stored.user_id)
        if user is None or not user.is_active:
            raise InactiveUserError("User account is unavailable.")

        stored.revoked_at = datetime.now(UTC)
        pair = await self._issue_token_pair(user)
        await self._uow.commit()
        return pair

    async def logout(self, raw_refresh_token: str) -> None:
        """Revoke a refresh token explicitly."""
        digest = self._jwt.hash_refresh_token(raw_refresh_token)
        stored = await self._tokens.get_by_hash(digest)
        if stored is not None and stored.revoked_at is None:
            stored.revoked_at = datetime.now(UTC)
            await self._uow.commit()

    async def list_team_users(self, params: PageParams) -> Page[User]:
        items = list(
            await self._users.list_team_users(offset=params.offset, limit=params.page_size)
        )
        total = await self._users.count_team_users()
        return self.paginate(items, total, params)

    async def update_user(self, user_id: int, payload: UserUpdate, *, actor_id: int) -> User:
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise NotFoundError(f"User {user_id} not found.", code="auth.user_not_found")
        if user.is_system_bot:
            raise ForbiddenError("System accounts cannot be edited.", code="auth.system_account")
        if user.id == actor_id and (
            (payload.role is not None and payload.role.value != user.role)
            or payload.is_active is False
        ):
            # Django parity: an Admin cannot demote or deactivate themselves (lock-out guard).
            raise ForbiddenError(
                "You cannot change your own role or active state.", code="auth.self_change"
            )
        if payload.password is not None:
            user.hashed_password = self._hasher.hash(payload.password)
            await self._tokens.revoke_all_for_user(user.id)
        if payload.is_active is False:
            await self._tokens.revoke_all_for_user(user.id)
        if payload.email is not None:
            user.email = payload.email.strip()
        if payload.full_name is not None:
            user.full_name = payload.full_name.strip()
        if payload.role is not None:
            user.role = payload.role.value
        if payload.is_active is not None:
            user.is_active = payload.is_active
        if payload.timezone is not None:
            user.timezone = payload.timezone
        await self._uow.commit()
        return user

    async def _issue_token_pair(self, user: User) -> TokenPairRead:
        access = self._jwt.create_access_token(
            subject=str(user.id),
            role=user.role,
            extra_claims={"username": user.username},
        )
        raw_refresh, refresh_hash = self._jwt.generate_refresh_token()
        await self._tokens.add(
            RefreshToken(
                user_id=user.id,
                token_hash=refresh_hash,
                expires_at=datetime.now(UTC) + self._refresh_ttl,
            )
        )
        return TokenPairRead(
            access_token=access,
            refresh_token=raw_refresh,
            token_type="bearer",  # noqa: S106
            role=user.role,
        )
