"""Service-backed AgentTools connecting AI agents to CRM, Google Workspace, Ops, and each other."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.modules.crm.services.customer_service import CustomerService
from app.modules.crm.services.meeting_service import MeetingService
from app.modules.crm.services.opportunity_service import OpportunityService
from app.modules.google_workspace.services.calendar_service import GoogleCalendarService
from app.modules.google_workspace.services.drive_service import GoogleDriveService
from app.modules.google_workspace.services.sheets_service import GoogleSheetsService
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
from app.shared.schemas import PageParams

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
    pms: ProjectService | None = None,
    knowledge_repo: KnowledgeRepository,
    memory_repo: AgentMemoryRepository,
    delegate_fn: AgentDelegateFn | None = None,
) -> ToolRegistry:
    """Assemble and register all domain tools wired cleanly to concrete services (DIP)."""
    registry = ToolRegistry()

    # ------------------------------------------------------------------
    # 1. CRM Tools (crm_assistant)
    # ------------------------------------------------------------------
    async def _create_customer(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        customer, created = await customers.get_or_create_customer(
            name=args["name"],
            email=args.get("email", ""),
            phone=args.get("phone", ""),
            company=args.get("company", ""),
            notes=args.get("notes", ""),
            website=args.get("website", ""),
            source=f"ai:{ctx.agent_id}",
            owner_id=ctx.user_id,
        )
        return ToolResult(
            ok=True,
            data={
                "created": created,
                "id": customer.id,
                "name": customer.name,
                "email": customer.email,
                "phone": customer.phone,
                "company": customer.company,
            },
        )

    async def _list_customers(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        page = await customers.list_customers(
            query=args.get("query", ""),
            params=PageParams(page=1, page_size=min(int(args.get("limit", 10)), 25)),
        )
        return ToolResult(
            ok=True,
            data=[
                {
                    "id": c.id,
                    "name": c.name,
                    "email": c.email,
                    "phone": c.phone,
                    "company": c.company,
                }
                for c in page.items
            ],
        )

    async def _get_customer(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        c = await customers.get_customer(int(args["customer_id"]))
        facts = await customers.get_talking_points(c.id)
        return ToolResult(
            ok=True,
            data={
                "id": c.id,
                "name": c.name,
                "email": c.email,
                "phone": c.phone,
                "company": c.company,
                "notes": c.notes,
                "facts": [{"kind": f.kind, "text": f.text} for f in facts],
            },
        )

    async def _remember_customer_fact(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        fact = await customers.remember_fact(
            customer_id=int(args["customer_id"]),
            kind=args.get("kind", "note"),
            text=args["text"],
            importance=int(args.get("importance", 2)),
            key=args.get("key", ""),
            added_by_ai=True,
        )
        return ToolResult(ok=True, data={"fact_id": fact.id, "customer_id": fact.customer_id})

    async def _create_opportunity(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        opp = await opportunities.create_lead_and_opportunity(
            customer_name=args["customer_name"],
            title=args["title"],
            email=args.get("email", ""),
            phone=args.get("phone", ""),
            company=args.get("company", ""),
            details=args.get("details", ""),
            estimated_value=Decimal(str(args.get("estimated_value", "0"))),
            currency=args.get("currency", "INR"),
            assigned_to_id=ctx.user_id,
            source=f"ai:{ctx.agent_id}",
            thread_id=ctx.thread_id,
        )
        return ToolResult(
            ok=True,
            data={
                "id": opp.id,
                "reference": opp.reference,
                "customer_id": opp.customer_id,
                "status": opp.status,
            },
        )

    async def _list_opportunities(_ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        page = await opportunities.list_opportunities(
            status=args.get("status"),
            customer_id=args.get("customer_id"),
            params=PageParams(page=1, page_size=min(int(args.get("limit", 10)), 25)),
        )
        return ToolResult(
            ok=True,
            data=[
                {
                    "id": o.id,
                    "reference": o.reference,
                    "title": o.title,
                    "status": o.status,
                    "customer_id": o.customer_id,
                    "estimated_value": str(o.estimated_value),
                }
                for o in page.items
            ],
        )

    async def _create_followup(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        raw_due = str(args.get("due_at_iso") or "").strip()
        due_at: datetime | None = None
        if raw_due:
            try:
                parsed = datetime.fromisoformat(raw_due.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=ZoneInfo(ctx.timezone))
                due_at = parsed.astimezone(UTC)
            except ValueError:
                return ToolResult(
                    ok=False,
                    data=None,
                    error=f"Invalid due_at_iso '{raw_due}'. Pass ISO-8601 datetime.",
                )
        fu = await followups.create_follow_up(
            title=args["title"],
            note=args.get("note", ""),
            kind=args.get("kind", "follow_up"),
            priority=args.get("priority", "normal"),
            due_at=due_at,
            assigned_to_id=ctx.user_id,
            created_by_id=ctx.user_id,
            source=f"ai:{ctx.agent_id}",
            related_url="/follow-ups",
        )
        return ToolResult(
            ok=True,
            data={
                "id": fu.id,
                "title": fu.title,
                "kind": fu.kind,
                "priority": fu.priority,
                "status": fu.status,
                "due_at": fu.due_at.isoformat() if fu.due_at else None,
                "url": "/follow-ups",
            },
        )

    # ------------------------------------------------------------------
    # 2. Google Workspace Tools (Calendar, Meet, Sheets, Drive)
    # ------------------------------------------------------------------
    async def _schedule_google_meeting(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        start_at = datetime.fromisoformat(args["start_at_iso"])
        duration = int(args.get("duration_minutes", 30))
        end_at = (
            datetime.fromisoformat(args["end_at_iso"])
            if args.get("end_at_iso")
            else start_at + timedelta(minutes=duration)
        )
        attendees = list(args.get("attendees") or [])
        with_meet = bool(args.get("with_google_meet", True))
        customer_id = args.get("customer_id")

        if customer_id is not None:
            m = await meetings.schedule_meeting(
                title=args["title"],
                description=args.get("description", ""),
                customer_id=int(customer_id),
                opportunity_id=args.get("opportunity_id"),
                start_at=start_at,
                end_at=end_at,
                timezone_name=args.get("timezone", ctx.timezone),
                attendees=attendees,
                organizer_id=ctx.user_id,
                sync_to_google=True,
                with_google_meet=with_meet,
            )
            return ToolResult(
                ok=True,
                data={
                    "crm_meeting_id": m.id,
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
            timezone_name=args.get("timezone", ctx.timezone),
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

    async def _create_project(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        if pms is None:
            return ToolResult(ok=False, data=None, error="PMS service not wired.")
        proj = await pms.create_project(
            name=args["name"],
            description=args.get("description", ""),
            customer_id=args.get("customer_id"),
            owner_id=ctx.user_id,
        )
        return ToolResult(ok=True, data={"id": proj.id, "name": proj.name, "status": proj.status})

    async def _list_projects(ctx: ToolContext, _args: dict[str, Any]) -> ToolResult:
        if pms is None:
            return ToolResult(ok=False, data=None, error="PMS service not wired.")
        from app.core.permissions import AuthenticatedPrincipal, UserRole

        actor = AuthenticatedPrincipal(user_id=ctx.user_id or 0, username="ai", role=UserRole.ADMIN)
        page = await pms.list_projects(actor=actor, params=PageParams(page=1, page_size=20))
        return ToolResult(
            ok=True,
            data=[{"id": p.id, "name": p.name, "status": p.status} for p in page.items],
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
            name="create_customer",
            description=(
                "Create or deduplicate a CRM customer with basic info "
                "(name, email, phone, company, notes)."
            ),
            parameters_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "email": {"type": "string"},
                    "phone": {"type": "string"},
                    "company": {"type": "string"},
                    "website": {"type": "string"},
                    "notes": {"type": "string"},
                },
                "required": ["name"],
            },
            handler=_create_customer,
        ),
        FunctionalAgentTool(
            name="list_customers",
            description="Search/list CRM customers by name, company, email, or phone.",
            parameters_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
            },
            handler=_list_customers,
        ),
        FunctionalAgentTool(
            name="get_customer",
            description="Fetch CRM customer details and remembered talking-point facts.",
            parameters_schema={
                "type": "object",
                "properties": {"customer_id": {"type": "integer"}},
                "required": ["customer_id"],
            },
            handler=_get_customer,
        ),
        FunctionalAgentTool(
            name="remember_customer_fact",
            description="Save an important note/preference/risk fact on a CRM customer.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "customer_id": {"type": "integer"},
                    "kind": {"type": "string"},
                    "text": {"type": "string"},
                    "importance": {"type": "integer"},
                    "key": {"type": "string"},
                },
                "required": ["customer_id", "text"],
            },
            handler=_remember_customer_fact,
        ),
        FunctionalAgentTool(
            name="create_opportunity",
            description="Create a CRM sales opportunity/lead (auto-creates or links customer).",
            parameters_schema={
                "type": "object",
                "properties": {
                    "customer_name": {"type": "string"},
                    "title": {"type": "string"},
                    "email": {"type": "string"},
                    "phone": {"type": "string"},
                    "company": {"type": "string"},
                    "details": {"type": "string"},
                    "estimated_value": {"type": "number"},
                    "currency": {"type": "string"},
                },
                "required": ["customer_name", "title"],
            },
            handler=_create_opportunity,
        ),
        FunctionalAgentTool(
            name="list_opportunities",
            description="List CRM opportunities filtered optionally by status or customer_id.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "status": {"type": "string"},
                    "customer_id": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
            },
            handler=_list_opportunities,
        ),
        FunctionalAgentTool(
            name="create_followup",
            description="Schedule a workspace follow-up reminder or todo.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "note": {"type": "string"},
                    "kind": {"type": "string"},
                    "priority": {"type": "string"},
                    "due_at_iso": {"type": "string"},
                },
                "required": ["title"],
            },
            handler=_create_followup,
        ),
        FunctionalAgentTool(
            name="schedule_google_meeting",
            description=(
                "Create a Google Calendar event WITH a Google Meet link "
                "(and save in CRM if customer_id is passed)."
            ),
            parameters_schema={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "start_at_iso": {"type": "string", "description": "ISO 8601 start timestamp"},
                    "end_at_iso": {
                        "type": "string",
                        "description": "Optional ISO 8601 end timestamp",
                    },
                    "duration_minutes": {"type": "integer", "default": 30},
                    "timezone": {"type": "string"},
                    "attendees": {"type": "array", "items": {"type": "string"}},
                    "customer_id": {"type": "integer"},
                    "opportunity_id": {"type": "integer"},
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
            name="create_project",
            description="Create a delivery project in PMS.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "customer_id": {"type": "integer"},
                },
                "required": ["name"],
            },
            handler=_create_project,
        ),
        FunctionalAgentTool(
            name="list_projects",
            description="List PMS projects.",
            parameters_schema={"type": "object", "properties": {}},
            handler=_list_projects,
        ),
        FunctionalAgentTool(
            name="delegate_to_agent",
            description=(
                "Route or collaborate with a specialist agent ('sales_assistant', "
                "'workspace_assistant', 'studio_producer', 'project_planner', "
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

    from app.modules.hello_guy_ai.engine.extended_tools import register_extended_tools

    session = getattr(knowledge_repo, "session", None) or getattr(knowledge_repo, "_session", None)
    if session is not None:
        register_extended_tools(
            registry,
            session=session,
            customers=customers,
            opportunities=opportunities,
            pms=pms,
        )
    return registry
