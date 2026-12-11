"""REST router for authentication, JWT refresh, and user management."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from app.core.dependencies import CacheDep, JwtProviderDep, UnitOfWorkDep
from app.core.permissions import RoleGuard, UserRole
from app.core.rate_limit import RateLimiter
from app.core.security import oauth2_scheme
from app.modules.auth_identity.api.schemas import (
    LoginRequest,
    RefreshRequest,
    TokenPairRead,
    UserCreate,
    UserRead,
    UserUpdate,
)
from app.modules.auth_identity.dependencies import (
    AdminPrincipalDep,
    AuthServiceDep,
    CurrentPrincipalDep,
    UserRepositoryDep,
    get_current_principal,
)
from app.modules.workspace_ops.dependencies import AuditJobServiceDep
from app.shared.schemas import AckResponse, Page, PageParams

router = APIRouter(tags=["Auth & Users"])

_auth_limiter = RateLimiter(scope="auth_login", max_requests=20, window_seconds=60)


@router.post("/auth/token", response_model=TokenPairRead, summary="Login with OAuth2 form")
async def login_form(
    request: Request,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    auth: AuthServiceDep,
    cache: CacheDep,
) -> TokenPairRead:
    await _auth_limiter.enforce(request, cache)
    return await auth.authenticate(username=form.username, password=form.password)


@router.post("/auth/login", response_model=TokenPairRead, summary="Login with JSON payload")
async def login_json(
    request: Request,
    payload: LoginRequest,
    auth: AuthServiceDep,
    cache: CacheDep,
) -> TokenPairRead:
    await _auth_limiter.enforce(request, cache)
    return await auth.authenticate(username=payload.username, password=payload.password)


@router.post("/auth/refresh", response_model=TokenPairRead, summary="Rotate refresh token")
async def refresh_token(payload: RefreshRequest, auth: AuthServiceDep) -> TokenPairRead:
    return await auth.refresh(payload.refresh_token)


@router.post("/auth/logout", response_model=AckResponse, summary="Revoke refresh token")
async def logout(payload: RefreshRequest, auth: AuthServiceDep) -> AckResponse:
    await auth.logout(payload.refresh_token)
    return AckResponse(message="Logged out successfully.")


@router.post(
    "/auth/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create team account (open for first Admin bootstrap, Admin-only afterwards)",
)
async def register_user(
    request: Request,
    payload: UserCreate,
    auth: AuthServiceDep,
    users_repo: UserRepositoryDep,
    uow: UnitOfWorkDep,
    jwt_provider: JwtProviderDep,
    cache: CacheDep,
    token: Annotated[str | None, Depends(oauth2_scheme)],
) -> UserRead:
    """Allow bootstrapping the very first user as Admin; enforce Admin thereafter."""
    existing_count = await users_repo.count()
    if existing_count > 0:
        principal = await get_current_principal(
            request=request, token=token, jwt_provider=jwt_provider, uow=uow, cache=cache
        )
        RoleGuard(UserRole.ADMIN).verify(principal)
    else:
        payload = payload.model_copy(update={"role": UserRole.ADMIN})
    return UserRead.model_validate(await auth.create_user(payload))


@router.get("/auth/me", response_model=UserRead, summary="Get current authenticated user")
async def me(
    principal: CurrentPrincipalDep,
    users_repo: UserRepositoryDep,
) -> UserRead:
    user = await users_repo.get_by_id(principal.user_id)
    return UserRead.model_validate(user)


@router.get("/users", response_model=Page[UserRead], summary="List team users (Admin only)")
async def list_users(
    _admin: AdminPrincipalDep,
    auth: AuthServiceDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[UserRead]:
    result = await auth.list_team_users(PageParams(page=page, page_size=page_size))
    return Page(
        items=[UserRead.model_validate(u) for u in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.post(
    "/users",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Admin creates user",
)
async def admin_create_user(
    payload: UserCreate,
    admin: AdminPrincipalDep,
    auth: AuthServiceDep,
    audit: AuditJobServiceDep,
) -> UserRead:
    created = await auth.create_user(payload)
    await audit.log_action(
        actor_id=admin.user_id,
        app="core",
        action="user_created",
        target_label=f"{created.username} ({created.role})",
        target_url="/settings",
    )
    return UserRead.model_validate(created)


@router.patch("/users/{user_id}", response_model=UserRead, summary="Admin updates user")
async def admin_update_user(
    user_id: int,
    payload: UserUpdate,
    admin: AdminPrincipalDep,
    auth: AuthServiceDep,
    audit: AuditJobServiceDep,
    cache: CacheDep,
) -> UserRead:
    updated = await auth.update_user(user_id, payload, actor_id=admin.user_id)
    await cache.delete(f"auth:principal:{user_id}")
    changed = sorted(k for k in payload.model_dump(exclude_unset=True) if k != "password")
    await audit.log_action(
        actor_id=admin.user_id,
        app="core",
        action="password_reset" if payload.password else "user_updated",
        target_label=f"{updated.username} ({updated.role}, active={updated.is_active})",
        target_url="/settings",
        metadata={"fields": changed},
    )
    return UserRead.model_validate(updated)
