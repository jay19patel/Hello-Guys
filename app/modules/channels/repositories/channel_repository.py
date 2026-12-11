"""Repositories for Channel accounts, contacts, idempotent messages, approvals, and auto-DM."""

from collections.abc import Sequence

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.channels.models.channel_models import (
    AutoReplyLog,
    AutoReplyRule,
    ChannelAccount,
    ChannelContact,
    ChannelGlobalConfig,
    ChannelMessage,
    PendingAIReply,
)


class ChannelConfigRepository(SQLAlchemyRepository[ChannelGlobalConfig, int]):
    model = ChannelGlobalConfig

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ChannelGlobalConfig)

    async def get_singleton(self) -> ChannelGlobalConfig:
        row = await self.get_by_id(1)
        if row is None:
            row = ChannelGlobalConfig(id=1)
            await self.add(row)
        return row

    async def increment_signature_failures(self) -> None:
        await self.get_singleton()  # make sure the row exists
        await self._session.execute(
            update(ChannelGlobalConfig)
            .where(ChannelGlobalConfig.id == 1)
            .values(signature_failures=ChannelGlobalConfig.signature_failures + 1)
        )


class ChannelAccountRepository(SQLAlchemyRepository[ChannelAccount, int]):
    model = ChannelAccount

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ChannelAccount)

    async def get_by_external(
        self, platform: str, external_account_id: str
    ) -> ChannelAccount | None:
        stmt = (
            select(ChannelAccount)
            .where(
                ChannelAccount.platform == platform,
                ChannelAccount.external_account_id == external_account_id,
                ChannelAccount.is_active.is_(True),
            )
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()


class ChannelContactRepository(SQLAlchemyRepository[ChannelContact, int]):
    model = ChannelContact

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ChannelContact)

    async def get_or_create(
        self, *, account_id: int, external_user_id: str, name: str = "", username: str = ""
    ) -> ChannelContact:
        stmt = select(ChannelContact).where(
            ChannelContact.account_id == account_id,
            ChannelContact.external_user_id == external_user_id,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            if name and not existing.name:
                existing.name = name
            return existing
        contact = ChannelContact(
            account_id=account_id,
            external_user_id=external_user_id,
            name=name,
            username=username,
        )
        await self.add(contact)
        return contact


class ChannelMessageRepository(SQLAlchemyRepository[ChannelMessage, int]):
    model = ChannelMessage

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, ChannelMessage)

    async def create_once(self, msg: ChannelMessage) -> tuple[ChannelMessage, bool]:
        """Idempotent savepoint insert preventing duplicate webhook message ingestion."""
        try:
            async with self._session.begin_nested():
                self._session.add(msg)
                await self._session.flush()
            return msg, True
        except IntegrityError:
            stmt = select(ChannelMessage).where(
                ChannelMessage.external_message_id == msg.external_message_id
            )
            return (await self._session.execute(stmt)).scalar_one(), False

    async def get_by_external_id(self, external_message_id: str) -> ChannelMessage | None:
        stmt = select(ChannelMessage).where(
            ChannelMessage.external_message_id == external_message_id
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_for_contact(
        self, contact_id: int, *, limit: int = 50
    ) -> Sequence[ChannelMessage]:
        stmt = (
            select(ChannelMessage)
            .where(ChannelMessage.contact_id == contact_id)
            .order_by(ChannelMessage.created_at.asc())
            .limit(limit)
        )
        return (await self._session.execute(stmt)).scalars().all()


class PendingAIReplyRepository(SQLAlchemyRepository[PendingAIReply, int]):
    model = PendingAIReply

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, PendingAIReply)

    async def claim_for_sending(self, pending_id: int) -> PendingAIReply | None:
        """Compare-and-swap transition from pending -> sending preventing double send."""
        stmt = (
            update(PendingAIReply)
            .where(PendingAIReply.id == pending_id, PendingAIReply.status == "pending")
            .values(status="sending")
        )
        res = await self._session.execute(stmt)
        if not getattr(res, "rowcount", 0):
            return None
        return await self.get_by_id(pending_id)


class AutoReplyRepository(SQLAlchemyRepository[AutoReplyRule, int]):
    model = AutoReplyRule

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, AutoReplyRule)

    async def list_active_for_account(self, account_id: int) -> Sequence[AutoReplyRule]:
        stmt = select(AutoReplyRule).where(
            AutoReplyRule.account_id == account_id, AutoReplyRule.is_active.is_(True)
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def record_log_once(
        self, *, rule_id: int, external_trigger_id: str, status: str, error: str = ""
    ) -> bool:
        try:
            async with self._session.begin_nested():
                self._session.add(
                    AutoReplyLog(
                        rule_id=rule_id,
                        external_trigger_id=external_trigger_id,
                        status=status,
                        error_message=error,
                    )
                )
                await self._session.flush()
            return True
        except IntegrityError:
            return False

    async def release_log(self, external_trigger_id: str) -> None:
        await self._session.execute(
            delete(AutoReplyLog).where(AutoReplyLog.external_trigger_id == external_trigger_id)
        )
