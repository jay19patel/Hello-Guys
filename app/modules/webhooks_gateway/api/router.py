"""Pydantic v2 DTOs and router for universal inbound/outbound webhooks."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.modules.auth_identity.dependencies import AdminPrincipalDep, CurrentPrincipalDep
from app.modules.webhooks_gateway.dependencies import WebhookGatewayDep
from app.shared.schemas import Page, PageParams


class WebhookEventLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    provider: str
    account_ref: str
    idempotency_key: str
    status: str
    attempts: int
    error_message: str
    payload_json: dict[str, Any]
    created_at: datetime


class OutboundWebhookCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=8, max_length=500)
    secret: str = ""
    subscribed_events: list[str] = Field(default_factory=list)


class OutboundWebhookRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    url: str
    subscribed_events_json: list[str]
    is_active: bool
    created_at: datetime


class WebhookIngestResponse(BaseModel):
    log_id: int
    created: bool
    status: str


router = APIRouter(prefix="/webhooks", tags=["Webhooks Gateway"])


@router.get("/logs", response_model=Page[WebhookEventLogRead])
async def list_webhook_logs(
    _principal: CurrentPrincipalDep,
    gateway: WebhookGatewayDep,
    provider: str | None = None,
    status_filter: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> Page[WebhookEventLogRead]:
    res = await gateway.list_logs(
        provider=provider,
        status=status_filter,
        params=PageParams(page=page, page_size=page_size),
    )
    return Page(
        items=[WebhookEventLogRead.model_validate(item) for item in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.post("/logs/{log_id}/replay", response_model=WebhookEventLogRead)
async def replay_webhook_log(
    log_id: int, _admin: AdminPrincipalDep, gateway: WebhookGatewayDep
) -> WebhookEventLogRead:
    return WebhookEventLogRead.model_validate(await gateway.replay_log(log_id))


@router.get("/outbound", response_model=list[OutboundWebhookRead])
async def list_outbound_webhooks(
    _admin: AdminPrincipalDep, gateway: WebhookGatewayDep
) -> list[OutboundWebhookRead]:
    return [OutboundWebhookRead.model_validate(e) for e in await gateway.list_outbound_endpoints()]


@router.post(
    "/outbound",
    response_model=OutboundWebhookRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_outbound_webhook(
    payload: OutboundWebhookCreate, _admin: AdminPrincipalDep, gateway: WebhookGatewayDep
) -> OutboundWebhookRead:
    ep = await gateway.create_outbound_endpoint(
        name=payload.name,
        url=payload.url,
        secret=payload.secret,
        subscribed_events=payload.subscribed_events,
    )
    return OutboundWebhookRead.model_validate(ep)


@router.get("/{provider}")
async def verify_provider_webhook(
    provider: str, request: Request, gateway: WebhookGatewayDep
) -> Response:
    challenge = await gateway.handle_challenge(
        provider=provider, account_ref="", query_params=request.query_params
    )
    return Response(content=challenge, media_type="text/plain")


@router.post("/{provider}", response_model=WebhookIngestResponse)
async def receive_provider_webhook(
    provider: str, request: Request, gateway: WebhookGatewayDep
) -> WebhookIngestResponse:
    raw = await request.body()
    log, created = await gateway.ingest(
        provider=provider,
        account_ref="",
        headers=request.headers,
        raw_body=raw,
    )
    return WebhookIngestResponse(log_id=log.id, created=created, status=log.status)


@router.post("/{provider}/{account_ref}", response_model=WebhookIngestResponse)
async def receive_scoped_webhook(
    provider: str, account_ref: str, request: Request, gateway: WebhookGatewayDep
) -> WebhookIngestResponse:
    raw = await request.body()
    log, created = await gateway.ingest(
        provider=provider,
        account_ref=account_ref,
        headers=request.headers,
        raw_body=raw,
    )
    return WebhookIngestResponse(log_id=log.id, created=created, status=log.status)
