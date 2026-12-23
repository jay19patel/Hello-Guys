"""FastAPI Depends() wiring for authentication and role guards."""

import json
from collections.abc import Awaitable, Callable
from typing import Annotated

import structlog
from fastapi import Depends, Request

from app.core.dependencies import (
    CacheDep,
    JwtProviderDep,
    SettingsDep,
    UnitOfWorkDep,
)
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.permissions import AuthenticatedPrincipal, RoleGuard, UserRole
from app.core.security import bearer_token
from app.modules.auth_identity.repositories.user_repository import (
    RefreshTokenRepository,
    UserRepository,
)
from app.modules.auth_identity.services.auth_service import AuthService


def get_user_repository(uow: UnitOfWorkDep) -> UserRepository:
    return UserRepository(uow.session)


def get_auth_service(
    uow: UnitOfWorkDep,
    jwt_provider: JwtProviderDep,
    settings: SettingsDep,
) -> AuthService:
    return AuthService(
        uow=uow,
        users=UserRepository(uow.session),
        tokens=RefreshTokenRepository(uow.session),
        jwt_provider=jwt_provider,
        refresh_ttl_days=settings.refresh_token_expire_days,
        admin_emails=settings.admin_email_set,
        # On a public server "first visitor becomes Admin" is a race; ADMIN_EMAILS decides there.
        open_first_admin=settings.app_env != "production",
    )


async def get_current_principal(
    request: Request,
    token: Annotated[str | None, Depends(bearer_token)],
    jwt_provider: JwtProviderDep,
    uow: UnitOfWorkDep,
    cache: CacheDep,
) -> AuthenticatedPrincipal:
    """Resolve and validate the authenticated user from Bearer header or HttpOnly cookie."""
    resolved_token = token or request.cookies.get("hg_access_token")
    if not resolved_token:
        raise UnauthorizedError("Missing Bearer authentication token.")
    claims = jwt_provider.decode_access_token(resolved_token)
    user_id = int(claims["sub"])
    cache_key = f"auth:principal:{user_id}"

    cached: bytes | None = None
    if cache is not None:
        try:
            cached = await cache.get(cache_key)
        except Exception as exc:
            structlog.get_logger(__name__).debug("principal_cache_read_failed", error=str(exc))

    if cached is not None:
        try:
            data = json.loads(cached.decode("utf-8"))
            if not data.get("is_active", True):
                raise ForbiddenError("User account is inactive.", code="auth.inactive_user")
            request.state.user_id = user_id  # whose Google account this request uses
            return AuthenticatedPrincipal(
                user_id=int(data["user_id"]),
                username=str(data["username"]),
                role=UserRole(str(data["role"])),
                is_active=bool(data["is_active"]),
                is_system_bot=bool(data.get("is_system_bot", False)),
            )
        except ForbiddenError:
            raise
        except Exception as exc:
            structlog.get_logger(__name__).debug("principal_cache_decode_failed", error=str(exc))

    user = await UserRepository(uow.session).get_by_id(user_id)
    if user is None:
        raise UnauthorizedError("Authenticated user no longer exists.")
    if not user.is_active:
        raise ForbiddenError("User account is inactive.", code="auth.inactive_user")

    request.state.user_id = user_id
    principal = AuthenticatedPrincipal(
        user_id=user.id,
        username=user.username,
        role=UserRole(user.role),
        is_active=user.is_active,
        is_system_bot=user.is_system_bot,
    )
    if cache is not None:
        try:
            payload = json.dumps(
                {
                    "user_id": principal.user_id,
                    "username": principal.username,
                    "role": str(principal.role),
                    "is_active": principal.is_active,
                    "is_system_bot": principal.is_system_bot,
                }
            ).encode("utf-8")
            await cache.set(cache_key, payload, ttl_seconds=30)
        except Exception as exc:
            structlog.get_logger(__name__).debug("principal_cache_write_failed", error=str(exc))
    return principal


def require_roles(*roles: UserRole) -> Callable[..., Awaitable[AuthenticatedPrincipal]]:
    """Build a FastAPI dependency enforcing specific RBAC roles."""
    guard = RoleGuard(*roles)

    async def _dependency(
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    ) -> AuthenticatedPrincipal:
        return guard.verify(principal)

    return _dependency


UserRepositoryDep = Annotated[UserRepository, Depends(get_user_repository)]
AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
CurrentPrincipalDep = Annotated[AuthenticatedPrincipal, Depends(get_current_principal)]
AdminPrincipalDep = Annotated[AuthenticatedPrincipal, Depends(require_roles(UserRole.ADMIN))]
StaffPrincipalDep = Annotated[
    AuthenticatedPrincipal, Depends(require_roles(UserRole.ADMIN, UserRole.AGENT))
]
