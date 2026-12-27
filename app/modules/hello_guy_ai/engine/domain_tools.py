"""Agent tool registry: Google Workspace, knowledge, memory and delegation tools live here;
CRM, projects, inbox and CMS/ops tools are registered from their own modules."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import CachePort
from app.modules.channels.services.channel_service import ChannelService
from app.modules.crm.services.billing_analytics_service import BillingService
from app.modules.crm.services.customer_service import CustomerService
from app.modules.crm.services.meeting_service import MeetingService
from app.modules.crm.services.opportunity_service import OpportunityService
from app.modules.google_workspace.services.calendar_service import GoogleCalendarService
from app.modules.google_workspace.services.drive_service import GoogleDriveService
from app.modules.google_workspace.services.gmail_service import GmailService
from app.modules.google_workspace.services.sheets_service import GoogleSheetsService
from app.modules.hello_guy_ai.engine.lookups import find_customer, find_deal
from app.modules.hello_guy_ai.engine.tool_protocol import (
    ToolContext,
    ToolRegistry,
    ToolResult,
)
from app.modules.hello_guy_ai.models.ai_models import AgentMemory
from app.modules.hello_guy_ai.repositories.ai_repository import (
    AgentMemoryRepository,
    KnowledgeRepository,
)
from app.modules.pms.services.pms_service import ProjectService
from app.modules.workspace_ops.services.followup_service import FollowUpService
from app.modules.workspace_ops.services.notification_service import NotificationService

ToolHandler = Callable[[ToolContext, dict[str, Any]], Awaitable[ToolResult]]
AgentDelegateFn = Callable[[str, str, ToolContext], Awaitable[str]]


@dataclass(slots=True)
class FunctionalAgentTool:
    """Reusable AgentTool wrapper avoiding duplicated tool class boilerplate."""

    name: str
    description: str
    parameters_schema: dict[str, Any]
    handler: ToolHandler
    requires_confirmation: bool = False

    async def execute(self, ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        try:
            return await self.handler(ctx, args)
        except Exception as exc:
            return ToolResult(ok=False, data=None, error=str(exc))


def build_default_tool_registry(
    *,
    customers: CustomerService,
    opportunities: OpportunityService,
    meetings: MeetingService,
    followups: FollowUpService,
    calendar: GoogleCalendarService,
    sheets: GoogleSheetsService,
    drive: GoogleDriveService,
    pms: ProjectService,
    billing: BillingService,
    channels: ChannelService,
    gmail: GmailService,
    notifier: NotificationService,
    cache: CachePort,
    session: AsyncSession,
    knowledge_repo: KnowledgeRepository,
    memory_repo: AgentMemoryRepository,
    delegate_fn: AgentDelegateFn | None = None,
) -> ToolRegistry:
    """Assemble and register all domain tools wired cleanly to concrete services (DIP)."""
    registry = ToolRegistry()

    def _at(raw: str, tz: str) -> datetime:
        """A time without an offset is the person's local time, not UTC."""
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=ZoneInfo(tz))

    # ------------------------------------------------------------------
    # Google Workspace Tools (Calendar, Meet, Sheets, Drive)
    # ------------------------------------------------------------------
    async def _schedule_google_meeting(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        tz = args.get("timezone") or ctx.timezone
        start_at = _at(args["start_at_iso"], tz)
        duration = int(args.get("duration_minutes") or 30)
        end_at = (
            _at(args["end_at_iso"], tz)
            if args.get("end_at_iso")
            else start_at + timedelta(minutes=duration)
        )
        attendees = list(args.get("attendees") or [])
        with_meet = bool(args.get("with_google_meet", True))
        deal_ref = args.get("deal") or args.get("opportunity_id")
        deal = await find_deal(session, deal_ref) if deal_ref else None
        customer_ref = args.get("customer") or args.get("customer_id")
        customer_id = (
            deal.customer_id
            if deal
            else (await find_customer(session, customer_ref)).id
            if customer_ref
            else None
        )

        if customer_id is not None:
            m = await meetings.schedule_meeting(
                title=args["title"],
                description=args.get("description", ""),
                customer_id=customer_id,
                opportunity_id=deal.id if deal else None,
                start_at=start_at,
                end_at=end_at,
                timezone_name=tz,
                attendees=attendees,
                organizer_id=ctx.user_id,
                sync_to_google=True,
                with_google_meet=with_meet,
            )
            return ToolResult(
                ok=True,
                data={
                    "crm_meeting_id": m.id,
                    "start_at": m.start_at.isoformat(),
                    "google_event_id": m.google_event_id,
                    "google_event_url": m.google_event_url,
                    "meet_url": m.meet_url,
                    "sync_error": m.sync_error,
                },
            )

        res = await calendar.create_meeting_event(
            title=args["title"],
            description=args.get("description", ""),
            start_at=start_at,
            end_at=end_at,
            timezone_name=tz,
            attendees=attendees,
            with_google_meet=with_meet,
        )
        return ToolResult(
            ok=True,
            data={
                "google_event_id": res.google_event_id,
                "google_event_url": res.google_event_url,
                "meet_url": res.meet_url,
            },
        )

    async def _list_calendar_events(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        events = await calendar.list_upcoming_events(max_results=int(args.get("max_results", 10)))
        return ToolResult(
            ok=True,
            data=[
                {
                    "id": ev.get("id"),
                    "summary": ev.get("summary"),
                    "start": ev.get("start"),
                    "meet_url": ev.get("hangoutLink", ""),
                }
                for ev in events
            ],
        )

    async def _create_google_sheet(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        sheet = await sheets.create_spreadsheet(
            title=args["title"],
            sheet_names=args.get("sheet_names"),
            headers=args.get("headers"),
            customer_id=args.get("customer_id"),
        )
        return ToolResult(
            ok=True,
            data={"spreadsheet_id": sheet.google_id, "name": sheet.name, "url": sheet.url},
        )

    async def _append_google_sheet_rows(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        res = await sheets.append_rows(
            spreadsheet_id=args["spreadsheet_id"],
            range_name=args.get("range_name", "Sheet1!A1"),
            rows=list(args["rows"]),
        )
        return ToolResult(ok=True, data=res)

    async def _read_google_sheet(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        vals = await sheets.read_range(
            spreadsheet_id=args["spreadsheet_id"],
            range_name=args.get("range_name", "Sheet1!A1:Z50"),
        )
        return ToolResult(ok=True, data={"values": vals})

    async def _create_google_doc(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        doc = await drive.create_document(
            name=args["name"],
            customer_id=args.get("customer_id"),
        )
        return ToolResult(
            ok=True, data={"google_id": doc.google_id, "name": doc.name, "url": doc.url}
        )

    # ------------------------------------------------------------------
    # 3. Knowledge, Memory, Time & Multi-Agent Delegation
    # ------------------------------------------------------------------
    async def _search_knowledge(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        query_words = [w.lower() for w in str(args["query"]).split() if len(w) > 1]
        docs = await knowledge_repo.list_enabled_documents()
        scored: list[tuple[int, dict[str, str]]] = []
        for doc in docs:
            chunks = doc.chunks_json or [doc.content]
            for chunk in chunks:
                low = chunk.lower()
                hits = sum(1 for w in query_words if w in low)
                if hits > 0:
                    scored.append((hits, {"title": doc.title, "snippet": chunk[:600]}))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return ToolResult(ok=True, data=[item[1] for item in scored[:5]])

    async def _update_memory(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        mem = AgentMemory(
            agent_id=ctx.agent_id,
            user_id=ctx.user_id,
            scope=args.get("scope", "agent"),
            content=args["content"],
            keywords=args.get("keywords", ""),
        )
        await memory_repo.add(mem)
        return ToolResult(ok=True, data={"memory_id": mem.id})

    async def _get_current_datetime(ctx: ToolContext, _args: dict[str, Any]) -> ToolResult:
        tz = ZoneInfo(ctx.timezone)
        now_local = datetime.now(tz)
        return ToolResult(
            ok=True,
            data={
                "iso": now_local.isoformat(),
                "utc": datetime.now(UTC).isoformat(),
                "timezone": ctx.timezone,
            },
        )

    async def _delegate_to_agent(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        if delegate_fn is None:
            return ToolResult(ok=False, data=None, error="Agent delegation is not enabled.")
        if ctx.delegation_depth >= 2:
            return ToolResult(
                ok=False, data=None, error="Maximum multi-agent delegation depth (2) reached."
            )
        reply = await delegate_fn(str(args["agent_id"]), str(args["instruction"]), ctx)
        return ToolResult(ok=True, data={"agent_id": args["agent_id"], "reply": reply})

    tools: list[FunctionalAgentTool] = [
        FunctionalAgentTool(
            name="schedule_google_meeting",
            description=(
                "Create a Google Calendar event WITH a Google Meet link "
                "(and save it on the CRM customer/deal when one is passed)."
            ),
            parameters_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "start_at_iso": {
                        "type": "string",
                        "description": "ISO 8601 start, local time unless an offset is given",
                    },
                    "end_at_iso": {
                        "type": "string",
                        "description": "Optional ISO 8601 end timestamp",
                    },
                    "duration_minutes": {"type": "integer", "default": 30},
                    "timezone": {"type": "string"},
                    "attendees": {"type": "array", "items": {"type": "string"}},
                    "customer": {"type": "string", "description": "Customer id or name"},
                    "deal": {"type": "string", "description": "Deal id, reference or title"},
                    "with_google_meet": {"type": "boolean", "default": True},
                },
                "required": ["title", "start_at_iso"],
            },
            handler=_schedule_google_meeting,
        ),
        FunctionalAgentTool(
            name="list_google_calendar_events",
            description="List upcoming events from connected Google Calendar.",
            parameters_schema={
                "type": "object",
                "properties": {"max_results": {"type": "integer"}},
            },
            handler=_list_calendar_events,
        ),
        FunctionalAgentTool(
            name="create_google_sheet",
            description="Create a new Google Spreadsheet with optional tab names and header row.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "sheet_names": {"type": "array", "items": {"type": "string"}},
                    "headers": {"type": "array", "items": {"type": "string"}},
                    "customer_id": {"type": "integer"},
                },
                "required": ["title"],
            },
            handler=_create_google_sheet,
        ),
        FunctionalAgentTool(
            name="append_google_sheet_rows",
            description="Append one or more data rows to an existing Google Spreadsheet.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "spreadsheet_id": {"type": "string"},
                    "range_name": {"type": "string", "default": "Sheet1!A1"},
                    "rows": {"type": "array", "items": {"type": "array", "items": {}}},
                },
                "required": ["spreadsheet_id", "rows"],
            },
            handler=_append_google_sheet_rows,
        ),
        FunctionalAgentTool(
            name="read_google_sheet",
            description="Read values from a Google Spreadsheet range.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "spreadsheet_id": {"type": "string"},
                    "range_name": {"type": "string", "default": "Sheet1!A1:Z50"},
                },
                "required": ["spreadsheet_id"],
            },
            handler=_read_google_sheet,
        ),
        FunctionalAgentTool(
            name="create_google_doc",
            description="Create a Google Doc in Drive.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "customer_id": {"type": "integer"},
                },
                "required": ["name"],
            },
            handler=_create_google_doc,
        ),
        FunctionalAgentTool(
            name="search_knowledge",
            description="Search internal SQLite knowledge base documents.",
            parameters_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            handler=_search_knowledge,
        ),
        FunctionalAgentTool(
            name="update_memory",
            description="Save a durable memory note for this agent or user.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "content": {"type": "string"},
                    "keywords": {"type": "string"},
                    "scope": {"type": "string"},
                },
                "required": ["content"],
            },
            handler=_update_memory,
        ),
        FunctionalAgentTool(
            name="get_current_datetime",
            description="Get current date/time in user's timezone and UTC.",
            parameters_schema={"type": "object", "properties": {}},
            handler=_get_current_datetime,
        ),
        FunctionalAgentTool(
            name="delegate_to_agent",
            description=(
                "Route or collaborate with a specialist agent ('sales_assistant', "
                "'inbox_assistant', 'workspace_assistant', 'project_planner', "
                "'solution_estimator', 'site_analyst', 'ops_analyst', 'website_assistant')."
            ),
            parameters_schema={
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string"},
                    "instruction": {"type": "string"},
                },
                "required": ["agent_id", "instruction"],
            },
            handler=_delegate_to_agent,
        ),
    ]

    for tool in tools:
        registry.register(tool)

    from app.modules.hello_guy_ai.engine.crm_tools import register_crm_tools
    from app.modules.hello_guy_ai.engine.extended_tools import register_extended_tools
    from app.modules.hello_guy_ai.engine.inbox_tools import register_inbox_tools
    from app.modules.hello_guy_ai.engine.pms_tools import register_pms_tools

    register_crm_tools(
        registry,
        session=session,
        customers=customers,
        opportunities=opportunities,
        billing=billing,
        followups=followups,
    )
    register_pms_tools(registry, session=session, pms=pms)
    register_inbox_tools(
        registry,
        session=session,
        channels=channels,
        gmail=gmail,
        notifier=notifier,
        cache=cache,
    )
    register_extended_tools(registry, session=session)
    return registry
