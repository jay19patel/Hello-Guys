"""Repositories for WebhookEventLog and OutboundWebhookEndpoint."""

from collections.abc import Sequence

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.webhooks_gateway.models.webhook_models import (
    OutboundWebhookEndpoint,
    WebhookEventLog,
)


class WebhookEventRepository(SQLAlchemyRepository[WebhookEventLog, int]):
    model = WebhookEventLog

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, WebhookEventLog)

    async def record_once(self, entry: WebhookEventLog) -> tuple[WebhookEventLog, bool]:
        """Idempotently record inbound webhook via savepoint."""
        try:
            async with self._session.begin_nested():
                self._session.add(entry)
                await self._session.flush()
            return entry, True
        except IntegrityError:
            stmt = select(WebhookEventLog).where(
                WebhookEventLog.provider == entry.provider,
                WebhookEventLog.idempotency_key == entry.idempotency_key,
            )
            existing = (await self._session.execute(stmt)).scalar_one()
            return existing, False

    async def list_logs(
        self,
        *,
        provider: str | None = None,
        status: str | None = None,
        query: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[Sequence[WebhookEventLog], int]:
        stmt = select(WebhookEventLog)
        count_stmt = select(func.count(WebhookEventLog.id))
        if provider:
            stmt = stmt.where(WebhookEventLog.provider == provider)
            count_stmt = count_stmt.where(WebhookEventLog.provider == provider)
        if status:
            stmt = stmt.where(WebhookEventLog.status == status)
            count_stmt = count_stmt.where(WebhookEventLog.status == status)
        if query and query.strip():
            like = f"%{query.strip()}%"
            cond = or_(
                WebhookEventLog.account_ref.ilike(like),
                WebhookEventLog.provider.ilike(like),
                WebhookEventLog.error_message.ilike(like),
                cast(WebhookEventLog.payload_json, Text).ilike(like),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        stmt = (
            stmt.order_by(WebhookEventLog.created_at.desc(), WebhookEventLog.id.desc())
            .offset(offset)
            .limit(limit)
        )
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total


class OutboundWebhookRepository(SQLAlchemyRepository[OutboundWebhookEndpoint, int]):
    model = OutboundWebhookEndpoint

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, OutboundWebhookEndpoint)

    async def list_active(self) -> Sequence[OutboundWebhookEndpoint]:
        stmt = select(OutboundWebhookEndpoint).where(OutboundWebhookEndpoint.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()
