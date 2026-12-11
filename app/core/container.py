"""Cross-module port registry and application container."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class PortRegistry:
    """Extensible registry enabling OCP plug-ins across feature modules in Phases 1+."""

    brief_resolvers: dict[str, Any] = field(default_factory=dict)
    search_providers: dict[str, Any] = field(default_factory=dict)
    portal_metric_providers: dict[str, Any] = field(default_factory=dict)
    webhook_adapters: dict[str, Any] = field(default_factory=dict)
    channel_senders: dict[str, Any] = field(default_factory=dict)
    knowledge_adapters: dict[str, Any] = field(default_factory=dict)
    agent_tools: dict[str, Any] = field(default_factory=dict)
