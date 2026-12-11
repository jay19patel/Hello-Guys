"""Real-time SSE / WebSocket broadcast hub backed by Redis Pub/Sub."""

import json
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis


@dataclass(frozen=True, slots=True)
class RealtimeEvent:
    """Typed message broadcast over Redis Pub/Sub channels."""

    event_type: str
    payload: dict[str, Any]
    emitted_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str | bytes) -> "RealtimeEvent":
        data = json.loads(raw)
        return cls(
            event_type=data["event_type"],
            payload=data["payload"],
            emitted_at=data["emitted_at"],
        )


class RealtimeHub:
    """Publishes and subscribes to live channel events for SSE/WebSocket streams."""

    def __init__(self, redis_client: Redis) -> None:
        self._redis = redis_client

    async def publish(self, channel: str, event: RealtimeEvent) -> None:
        await self._redis.publish(f"rt:{channel}", event.to_json())

    async def subscribe(self, channel: str) -> AsyncIterator[RealtimeEvent]:
        pubsub = self._redis.pubsub()
        await pubsub.subscribe(f"rt:{channel}")
        try:
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                data = message.get("data")
                if data is None:
                    continue
                yield RealtimeEvent.from_json(data)
        finally:
            await pubsub.unsubscribe(f"rt:{channel}")
            await pubsub.aclose()
