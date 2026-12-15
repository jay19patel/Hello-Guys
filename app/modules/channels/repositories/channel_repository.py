"""Repositories for Channel accounts, contacts, idempotent messages, approvals, and auto-DM."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import case, delete, func, select, update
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

    async def list_active_verify_tokens(self, platforms: tuple[str, ...]) -> list[str]:
        """Return non-empty custom verify tokens from active channel accounts."""
        stmt = select(ChannelAccount.verify_token).where(
            ChannelAccount.platform.in_(platforms),
            ChannelAccount.is_active.is_(True),
            ChannelAccount.verify_token != "",
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [tok for tok in rows if tok]

    async def get_summary_counts(self, account_id: int) -> dict[str, int]:
        """Aggregate message, contact, approval, and auto-DM counts for one account."""
        msg_stmt = select(
            func.count(ChannelMessage.id),
            func.coalesce(func.sum(case((ChannelMessage.direction == "incoming", 1), else_=0)), 0),
            func.coalesce(func.sum(case((ChannelMessage.direction == "outgoing", 1), else_=0)), 0),
            func.coalesce(
                func.sum(case((ChannelMessage.message_type == "comment", 1), else_=0)), 0
            ),
        ).where(ChannelMessage.account_id == account_id)
        total_msg, incoming, outgoing, comments = (await self._session.execute(msg_stmt)).one()

        contacts_count = (
            await self._session.execute(
                select(func.count(ChannelContact.id)).where(ChannelContact.account_id == account_id)
            )
        ).scalar_one()

        pending_count = (
            await self._session.execute(
                select(func.count(PendingAIReply.id)).where(
                    PendingAIReply.account_id == account_id,
                    PendingAIReply.status == "pending",
                )
            )
        ).scalar_one()

        rules_count = (
            await self._session.execute(
                select(func.count(AutoReplyRule.id)).where(
                    AutoReplyRule.account_id == account_id,
                    AutoReplyRule.is_active.is_(True),
                )
            )
        ).scalar_one()

        dm_sent_count = (
            await self._session.execute(
                select(func.count(AutoReplyLog.id))
                .join(AutoReplyRule, AutoReplyRule.id == AutoReplyLog.rule_id)
                .where(
                    AutoReplyRule.account_id == account_id,
                    AutoReplyLog.status == "sent",
                )
            )
        ).scalar_one()

        return {
            "total_messages": int(total_msg or 0),
            "incoming_messages": int(incoming or 0),
            "outgoing_messages": int(outgoing or 0),
            "comment_messages": int(comments or 0),
            "total_contacts": int(contacts_count or 0),
            "pending_approvals": int(pending_count or 0),
            "active_autorules": int(rules_count or 0),
            "autodm_sent": int(dm_sent_count or 0),
        }

    async def get_all_account_counts(self) -> dict[int, dict[str, int]]:
        """Batch-aggregate contact and message counts grouped by account_id."""
        counts: dict[int, dict[str, int]] = {}
        contact_rows = (
            await self._session.execute(
                select(ChannelContact.account_id, func.count(ChannelContact.id)).group_by(
                    ChannelContact.account_id
                )
            )
        ).all()
        for aid, cnt in contact_rows:
            entry = counts.setdefault(
                int(aid), {"contacts": 0, "messages": 0, "incoming": 0, "outgoing": 0}
            )
            entry["contacts"] = int(cnt or 0)

        msg_rows = (
            await self._session.execute(
                select(
                    ChannelMessage.account_id,
                    func.count(ChannelMessage.id),
                    func.coalesce(
                        func.sum(case((ChannelMessage.direction == "incoming", 1), else_=0)), 0
                    ),
                    func.coalesce(
                        func.sum(case((ChannelMessage.direction == "outgoing", 1), else_=0)), 0
                    ),
                ).group_by(ChannelMessage.account_id)
            )
        ).all()
        for aid, total, inc, out in msg_rows:
            entry = counts.setdefault(
                int(aid), {"contacts": 0, "messages": 0, "incoming": 0, "outgoing": 0}
            )
            entry["messages"] = int(total or 0)
            entry["incoming"] = int(inc or 0)
            entry["outgoing"] = int(out or 0)
        return counts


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

    async def list_for_account_with_counts(
        self, account_id: int, *, limit: int = 25
    ) -> list[tuple[ChannelContact, int]]:
        """List recent contacts on an account paired with their message count."""
        stmt = (
            select(ChannelContact, func.count(ChannelMessage.id).label("msg_count"))
            .outerjoin(ChannelMessage, ChannelMessage.contact_id == ChannelContact.id)
            .where(ChannelContact.account_id == account_id)
            .group_by(ChannelContact.id)
            .order_by(ChannelContact.updated_at.desc(), ChannelContact.id.desc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(row[0], int(row[1] or 0)) for row in rows]

    async def count_created_between(self, start: datetime, end: datetime) -> int:
        """Count channel contacts created within [start, end)."""
        stmt = select(func.count(ChannelContact.id)).where(
            ChannelContact.created_at >= start,
            ChannelContact.created_at < end,
        )
        return int((await self._session.execute(stmt)).scalar_one() or 0)

    async def list_directory_with_counts(
        self, *, limit: int = 40
    ) -> list[tuple[ChannelContact, ChannelAccount, int]]:
        """List contacts across all channels with parent account and message count."""
        stmt = (
            select(
                ChannelContact,
                ChannelAccount,
                func.count(ChannelMessage.id).label("msg_count"),
            )
            .join(ChannelAccount, ChannelAccount.id == ChannelContact.account_id)
            .outerjoin(ChannelMessage, ChannelMessage.contact_id == ChannelContact.id)
            .group_by(ChannelContact.id, ChannelAccount.id)
            .order_by(ChannelContact.updated_at.desc(), ChannelContact.id.desc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(row[0], row[1], int(row[2] or 0)) for row in rows]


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

    async def list_recent_for_account(
        self, account_id: int, *, limit: int = 25
    ) -> list[tuple[ChannelMessage, ChannelContact]]:
        """List most recent messages for an account paired with sender/recipient contact."""
        stmt = (
            select(ChannelMessage, ChannelContact)
            .join(ChannelContact, ChannelContact.id == ChannelMessage.contact_id)
            .where(ChannelMessage.account_id == account_id)
            .order_by(ChannelMessage.created_at.desc(), ChannelMessage.id.desc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(row[0], row[1]) for row in rows]

    async def list_window_rows(self, since: datetime) -> list[tuple[int, int, str, str, datetime]]:
        """Fetch lightweight message tuples from `since` onward for dashboard charts/KPIs."""
        stmt = select(
            ChannelMessage.account_id,
            ChannelMessage.contact_id,
            ChannelMessage.direction,
            ChannelMessage.message_type,
            ChannelMessage.created_at,
        ).where(ChannelMessage.created_at >= since)
        rows = (await self._session.execute(stmt)).all()
        return [(int(r[0]), int(r[1]), str(r[2]), str(r[3]), r[4]) for r in rows]

    async def list_recent_non_comment_rows(
        self, *, limit: int = 2000
    ) -> list[tuple[int, int, str, str, str, datetime]]:
        """Fetch recent non-comment messages ordered newest-first per contact."""
        stmt = (
            select(
                ChannelMessage.account_id,
                ChannelMessage.contact_id,
                ChannelMessage.direction,
                ChannelMessage.message_type,
                ChannelMessage.text,
                ChannelMessage.created_at,
            )
            .where(ChannelMessage.message_type != "comment")
            .order_by(
                ChannelMessage.contact_id.asc(),
                ChannelMessage.created_at.desc(),
                ChannelMessage.id.desc(),
            )
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(int(r[0]), int(r[1]), str(r[2]), str(r[3]), str(r[4] or ""), r[5]) for r in rows]

    async def list_recent_global(
        self, *, limit: int = 12
    ) -> list[tuple[ChannelMessage, ChannelContact, ChannelAccount]]:
        """List recent messages across all channel accounts."""
        stmt = (
            select(ChannelMessage, ChannelContact, ChannelAccount)
            .join(ChannelContact, ChannelContact.id == ChannelMessage.contact_id)
            .join(ChannelAccount, ChannelAccount.id == ChannelMessage.account_id)
            .order_by(ChannelMessage.created_at.desc(), ChannelMessage.id.desc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(row[0], row[1], row[2]) for row in rows]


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

    async def count_logs_by_status_between(
        self, start: datetime, end: datetime
    ) -> dict[str, int]:
        """Count auto-DM logs grouped by status within [start, end)."""
        stmt = (
            select(AutoReplyLog.status, func.count(AutoReplyLog.id))
            .where(AutoReplyLog.created_at >= start, AutoReplyLog.created_at < end)
            .group_by(AutoReplyLog.status)
        )
        rows = (await self._session.execute(stmt)).all()
        return {str(st): int(cnt or 0) for st, cnt in rows}

    async def list_active_for_account(self, account_id: int) -> Sequence[AutoReplyRule]:
        stmt = select(AutoReplyRule).where(
            AutoReplyRule.account_id == account_id, AutoReplyRule.is_active.is_(True)
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def list_for_account(self, account_id: int) -> Sequence[AutoReplyRule]:
        """Return all auto-DM rules (enabled or paused) for an account."""
        stmt = (
            select(AutoReplyRule)
            .where(AutoReplyRule.account_id == account_id)
            .order_by(AutoReplyRule.media_id.asc(), AutoReplyRule.id.asc())
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def get_for_account_media(
        self, account_id: int, media_id: str
    ) -> AutoReplyRule | None:
        """Fetch an account's default (media_id='') or post-specific auto-DM rule."""
        stmt = (
            select(AutoReplyRule)
            .where(
                AutoReplyRule.account_id == account_id,
                AutoReplyRule.media_id == media_id,
            )
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def sent_counts_by_media(self, account_id: int) -> dict[str, int]:
        """Count sent auto-DMs grouped by Instagram media_id."""
        stmt = (
            select(AutoReplyLog.media_id, func.count(AutoReplyLog.id))
            .join(AutoReplyRule, AutoReplyRule.id == AutoReplyLog.rule_id)
            .where(
                AutoReplyRule.account_id == account_id,
                AutoReplyLog.status == "sent",
                AutoReplyLog.media_id != "",
            )
            .group_by(AutoReplyLog.media_id)
        )
        rows = (await self._session.execute(stmt)).all()
        return {str(mid): int(cnt or 0) for mid, cnt in rows}

    async def list_logs_for_account(
        self, account_id: int, *, limit: int = 25
    ) -> list[tuple[AutoReplyLog, ChannelContact | None]]:
        """List recent Auto-DM comment execution logs with optional contact info."""
        stmt = (
            select(AutoReplyLog, ChannelContact)
            .join(AutoReplyRule, AutoReplyRule.id == AutoReplyLog.rule_id)
            .outerjoin(ChannelContact, ChannelContact.id == AutoReplyLog.contact_id)
            .where(
                (AutoReplyLog.account_id == account_id) | (AutoReplyRule.account_id == account_id)
            )
            .order_by(AutoReplyLog.created_at.desc(), AutoReplyLog.id.desc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(row[0], row[1]) for row in rows]

    async def list_window_rows(self, since: datetime) -> list[tuple[int, int, str, str, datetime]]:
        """Fetch lightweight message tuples from `since` onward for dashboard charts/KPIs."""
        stmt = select(
            ChannelMessage.account_id,
            ChannelMessage.contact_id,
            ChannelMessage.direction,
            ChannelMessage.message_type,
            ChannelMessage.created_at,
        ).where(ChannelMessage.created_at >= since)
        rows = (await self._session.execute(stmt)).all()
        return [(int(r[0]), int(r[1]), str(r[2]), str(r[3]), r[4]) for r in rows]

    async def list_recent_non_comment_rows(
        self, *, limit: int = 2000
    ) -> list[tuple[int, int, str, str, str, datetime]]:
        """Fetch recent non-comment messages ordered newest-first per contact."""
        stmt = (
            select(
                ChannelMessage.account_id,
                ChannelMessage.contact_id,
                ChannelMessage.direction,
                ChannelMessage.message_type,
                ChannelMessage.text,
                ChannelMessage.created_at,
            )
            .where(ChannelMessage.message_type != "comment")
            .order_by(
                ChannelMessage.contact_id.asc(),
                ChannelMessage.created_at.desc(),
                ChannelMessage.id.desc(),
            )
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(int(r[0]), int(r[1]), str(r[2]), str(r[3]), str(r[4] or ""), r[5]) for r in rows]

    async def list_recent_global(
        self, *, limit: int = 12
    ) -> list[tuple[ChannelMessage, ChannelContact, ChannelAccount]]:
        """List recent messages across all channel accounts."""
        stmt = (
            select(ChannelMessage, ChannelContact, ChannelAccount)
            .join(ChannelContact, ChannelContact.id == ChannelMessage.contact_id)
            .join(ChannelAccount, ChannelAccount.id == ChannelMessage.account_id)
            .order_by(ChannelMessage.created_at.desc(), ChannelMessage.id.desc())
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(row[0], row[1], row[2]) for row in rows]

    async def record_log_once(
        self,
        *,
        rule_id: int,
        external_trigger_id: str,
        status: str,
        error: str = "",
        account_id: int | None = None,
        contact_id: int | None = None,
        media_id: str = "",
        comment_text: str = "",
    ) -> bool:
        try:
            async with self._session.begin_nested():
                self._session.add(
                    AutoReplyLog(
                        rule_id=rule_id,
                        account_id=account_id,
                        contact_id=contact_id,
                        media_id=media_id,
                        comment_text=comment_text,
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
