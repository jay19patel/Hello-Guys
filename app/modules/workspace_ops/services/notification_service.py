"""Notification service with once-per-URL deduplication and RealtimeHub push."""

from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse

from app.core.base_service import BaseService
from app.core.realtime import RealtimeEvent, RealtimeHub
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.workspace_ops.models.notification import GlobalNotification
from app.modules.workspace_ops.repositories.notification_repository import (
    NotificationRepository,
)
from app.shared.schemas import Page, PageParams


def safe_url(url: str | None, default: str = "") -> str:
    """Keep a same-site path ('/x', not '//x') or an http(s) URL; anything else becomes default."""
    url = (url or "").strip()
    if not url or any(ord(c) < 33 or c == "\\" for c in url):
        return default
    if url.startswith("/"):
        return default if url.startswith("//") else url
    parsed = urlparse(url)
    return url if parsed.scheme in ("http", "https") and parsed.netloc else default


class NotificationService(BaseService):
    """Creates, lists, and marks notifications read for team users."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        repo: NotificationRepository,
        realtime: RealtimeHub | None,
    ) -> None:
        self._uow = uow
        self._repo = repo
        self._realtime = realtime

    async def notify(
        self,
        *,
        user_ids: Sequence[int],
        title: str,
        body: str = "",
        url: str = "",
        category: str = "general",
        level: str = "info",
        metadata: dict[str, Any] | None = None,
        once_per_url: bool = False,
        commit: bool = True,
    ) -> list[GlobalNotification]:
        """Deliver notifications cleanly with optional unread-URL deduplication."""
        created: list[GlobalNotification] = []
        for uid in set(user_ids):
            if (
                once_per_url
                and url
                and await self._repo.exists_unread_for_url(uid, safe_url(url)[:500])
            ):
                continue
            item = GlobalNotification(
                user_id=uid,
                title=title[:200],
                body=body,
                url=safe_url(url)[:500],
                category=category,
                level=level,
                metadata_json=metadata or {},
            )
            await self._repo.add(item)
            created.append(item)

        if commit and created:
            await self._uow.commit()

        if self._realtime is not None:
            for item in created:
                await self._realtime.publish(
                    f"notifications:{item.user_id}",
                    RealtimeEvent(
                        event_type="notification.created",
                        payload={
                            "id": item.id,
                            "title": item.title,
                            "category": item.category,
                            "level": item.level,
                            "url": item.url,
                        },
                    ),
                )
        return created

    async def list_inbox(
        self,
        user_id: int,
        *,
        unread_only: bool = False,
        category: str | None = None,
        params: PageParams,
    ) -> Page[GlobalNotification]:
        items = list(
            await self._repo.list_for_user(
                user_id,
                unread_only=unread_only,
                category=category,
                offset=params.offset,
                limit=params.page_size,
            )
        )
        total = await self._repo.count_for_user(user_id, unread_only=unread_only, category=category)
        return self.paginate(items, total, params)

    async def unread_count(self, user_id: int) -> int:
        return await self._repo.count_for_user(user_id, unread_only=True)

    async def mark_read(self, user_id: int, ids: list[int] | None = None) -> int:
        count = await self._repo.mark_read(user_id, ids=ids)
        await self._uow.commit()
        return count
