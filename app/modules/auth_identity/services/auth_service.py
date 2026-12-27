"""Google sign-in, JWT rotation, and RBAC team management service."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.core.base_service import BaseService
from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.permissions import UserRole
from app.core.security import PyJWTProvider
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.api.schemas import (
    TokenPairRead,
    UserCreate,
    UserUpdate,
)
from app.modules.auth_identity.exceptions import (
    EmailAlreadyExistsError,
    InactiveUserError,
    InvalidCredentialsError,
    NotInvitedError,
)
from app.modules.auth_identity.models.user import RefreshToken, User
from app.modules.auth_identity.repositories.user_repository import (
    RefreshTokenRepository,
    UserRepository,
)
from app.shared.schemas import Page, PageParams

# Parallel requests (restored tabs, browser prefetch) can all carry a token rotated a moment ago.
REFRESH_REUSE_GRACE = timedelta(seconds=30)


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize naive SQLite datetimes cleanly to UTC."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


@dataclass(frozen=True, slots=True)
class GoogleIdentity:
    """Who Google says just signed in."""

    sub: str
    email: str
    email_verified: bool
    name: str = ""
    picture: str = ""


class AuthService(BaseService):
    """Handles Google identities, JWT issuance/rotation, and role governance."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        users: UserRepository,
        tokens: RefreshTokenRepository,
        jwt_provider: PyJWTProvider,
        refresh_ttl_days: int = 14,
        admin_emails: frozenset[str] = frozenset(),
        open_first_admin: bool = False,
    ) -> None:
        self._uow = uow
        self._users = users
        self._tokens = tokens
        self._jwt = jwt_provider
        self._refresh_ttl = timedelta(days=refresh_ttl_days)
        self._admin_emails = admin_emails
        self._open_first_admin = open_first_admin

    async def create_user(self, payload: UserCreate) -> User:
        """Invite a team member; the account is linked on their first Google sign-in."""
        user = await self._add_user(
            email=payload.email, full_name=payload.full_name, role=payload.role
        )
        await self._uow.commit()
        return user

    async def _add_user(self, *, email: str, full_name: str, role: UserRole) -> User:
        email = email.strip().lower()
        if await self._users.list_by_email(email):
            raise EmailAlreadyExistsError(f"{email} is already in the team.")
        user = User(
            username=email,
            email=email,
            full_name=full_name.strip(),
            role=role.value,
            is_active=True,
            is_system_bot=role == UserRole.SYSTEM_BOT,
        )
        await self._users.add(user)
        return user

    async def resolve_google_user(self, identity: GoogleIdentity) -> tuple[User, bool]:
        """Map a Google identity to a team member; returns (user, is_first_sign_in).

        Does not commit: the caller stores the Google tokens and starts the session first.
        """
        if not identity.sub or not identity.email or not identity.email_verified:
            raise InvalidCredentialsError("Google did not confirm this email address.")
        user = await self._users.get_by_google_sub(identity.sub)
        first = user is None
        if user is None:
            user = await self._match_invited(identity)
            user.google_sub = identity.sub
        if user.is_system_bot or not user.is_active:
            raise InactiveUserError("This account is disabled. Ask your admin.")
        user.avatar_url = identity.picture
        if identity.name and user.full_name in ("", user.username):  # never typed by a person
            user.full_name = identity.name[:200]
        await self._users.save(user)
        return user, first

    async def _match_invited(self, identity: GoogleIdentity) -> User:
        email = identity.email.strip().lower()
        matches = await self._users.list_by_email(email)
        if matches:
            # Two rows with one email, or a row already tied to another Google id: never guess.
            if len(matches) > 1 or matches[0].google_sub:
                raise NotInvitedError(
                    "This email is linked to a different Google account. Ask your admin."
                )
            return matches[0]

        team_size = await self._users.count_team_users()
        is_owner = email in self._admin_emails or (
            self._open_first_admin and not self._admin_emails and team_size == 0
        )
        if not is_owner:
            raise NotInvitedError(f"{email} is not invited. Ask your admin to add this email.")
        if team_size == 1:
            # The founder's old password account had another email: keep it and all its records.
            sole = (await self._users.list_team_users(limit=1))[0]
            if sole.google_sub is None and sole.role == UserRole.ADMIN.value:
                sole.email = email
                return sole
        return await self._add_user(email=email, full_name=identity.name, role=UserRole.ADMIN)

    async def start_session(self, user: User) -> TokenPairRead:
        """Issue the app's own token pair for an already verified user."""
        pair = await self._issue_token_pair(user)
        await self._uow.commit()
        return pair

    async def update_profile(
        self, user_id: int, *, full_name: str, phone: str, job_title: str, about: str
    ) -> None:
        """A person edits their own details; email and photo stay with Google."""
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise NotFoundError(f"User {user_id} not found.", code="auth.user_not_found")
        user.full_name = full_name.strip()
        user.phone = phone.strip()
        user.job_title = job_title.strip()
        user.about = about.strip()
        await self._uow.commit()

    async def refresh(self, raw_refresh_token: str) -> TokenPairRead:
        """Rotate an active refresh token; revokes all user sessions on token reuse."""
        digest = self._jwt.hash_refresh_token(raw_refresh_token)
        stored = await self._tokens.get_by_hash(digest)
        if stored is None:
            raise InvalidCredentialsError("Invalid refresh token.")

        # Logout and revoke-all also expire tokens, so only rotated tokens reach the reuse check.
        if _ensure_utc(stored.expires_at) <= datetime.now(UTC):
            raise InvalidCredentialsError("Refresh token has expired.")

        if (
            stored.revoked_at is not None
            and datetime.now(UTC) - _ensure_utc(stored.revoked_at) > REFRESH_REUSE_GRACE
        ):
            # Reuse long after rotation looks like theft: revoke user's active session chain.
            await self._tokens.revoke_all_for_user(stored.user_id)
            await self._uow.commit()
            raise InvalidCredentialsError("Refresh token was already revoked.")

        user = await self._users.get_by_id(stored.user_id)
        if user is None or not user.is_active:
            raise InactiveUserError("User account is unavailable.")

        # Keep the first rotation time so repeated reuse cannot stretch the grace window.
        stored.revoked_at = stored.revoked_at or datetime.now(UTC)
        pair = await self._issue_token_pair(user)
        await self._uow.commit()
        return pair

    async def logout(self, raw_refresh_token: str) -> None:
        """Revoke a refresh token explicitly."""
        digest = self._jwt.hash_refresh_token(raw_refresh_token)
        stored = await self._tokens.get_by_hash(digest)
        if stored is not None:
            now = datetime.now(UTC)
            stored.revoked_at = stored.revoked_at or now
            stored.expires_at = now  # expired, so the rotation grace never revives it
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
        if payload.is_active is False:
            await self._tokens.revoke_all_for_user(user.id)
        if payload.email is not None:
            email = payload.email.strip().lower()
            if email != user.email.lower():
                if user.google_sub:
                    raise ForbiddenError(
                        "This person already signed in with Google; their email cannot change.",
                        code="auth.email_locked",
                    )
                if await self._users.list_by_email(email):
                    raise EmailAlreadyExistsError(f"{email} is already in the team.")
                user.email = email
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
