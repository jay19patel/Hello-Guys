"""Tool execution contract and registry adhering to ISP and OCP."""

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(slots=True)
class ToolContext:
    """Runtime execution context passed to every AgentTool invocation."""

    user_id: int | None
    agent_id: str
    thread_id: str
    run_id: str
    timezone: str = "Asia/Kolkata"
    delegation_depth: int = 0
    # The person's own conversation; delegated sub-runs keep pointing at it.
    root_thread_id: str = ""


@dataclass(frozen=True, slots=True)
class ToolResult:
    """Normalized JSON-serializable tool response."""

    ok: bool
    data: Any
    error: str = ""


@runtime_checkable
class AgentTool(Protocol):
    """Single-tool protocol decoupled from agent loop orchestration."""

    name: str
    description: str
    parameters_schema: dict[str, Any]
    requires_confirmation: bool

    async def execute(self, ctx: ToolContext, args: dict[str, Any]) -> ToolResult: ...


@dataclass(slots=True)
class ToolRegistry:
    """Holds all registered AgentTools and filters per-agent OpenAI tool specs."""

    _tools: dict[str, AgentTool] = field(default_factory=dict)

    def register(self, tool: AgentTool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> AgentTool | None:
        return self._tools.get(name)

    def list_for_agent(self, allowed_names: list[str] | None = None) -> list[AgentTool]:
        if not allowed_names:
            return list(self._tools.values())
        return [self._tools[n] for n in allowed_names if n in self._tools]

    def openai_specs(self, allowed_names: list[str] | None = None) -> list[dict[str, Any]]:
        """Format tools into standard OpenAI function-calling schema."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters_schema,
                },
            }
            for tool in self.list_for_agent(allowed_names)
        ]
