"""Project Manager tools: projects, members, milestones, tasks and time logs.

Every call acts as the signed-in person, so non-admins only see and change the projects they
own or are members of, exactly like the Projects pages. Projects, tasks, milestones and people
can be named instead of numbered.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import AuthenticatedPrincipal
from app.modules.crm.services.customer_profile_service import CustomerProfileService
from app.modules.hello_guy_ai.engine.lookups import (
    acting_user,
    choice,
    find_customer,
    find_deal,
    find_user,
    parse_date,
    pick,
    ref_text,
)
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext, ToolRegistry, ToolResult
from app.modules.pms.exceptions import ProjectNotFoundError, TaskNotFoundError
from app.modules.pms.models.pms_models import Milestone, Project, Task
from app.modules.pms.services.pms_service import ProjectService, track
from app.modules.workspace_ops.services.followup_service import local_tz
from app.shared.constants import MAX_PAGE_SIZE
from app.shared.schemas import PageParams

TASK_STATUSES = ProjectService.BOARD_COLUMNS
TASK_PRIORITIES = ("low", "medium", "high", "urgent")
PROJECT_STATUSES = ("active", "on_hold", "completed", "archived")
_OPEN = ("open", "working", "review")
_CLEAR = ("", "none", "null", "nobody", "unassigned", "clear")
_STATUS_ALIASES = {
    "todo": "open",
    "to_do": "open",
    "new": "open",
    "in_progress": "working",
    "doing": "working",
    "started": "working",
    "in_review": "review",
    "completed": "done",
    "complete": "done",
    "finished": "done",
    "canceled": "cancelled",
}


def _money(value: Any, label: str) -> Decimal:
    try:
        return Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"Invalid {label} '{value}'.") from None


def _given(args: dict[str, Any], key: str) -> bool:
    """Local models send null for fields they mean to leave alone."""
    return args.get(key) is not None


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value else None


def _task_status(value: Any) -> str:
    raw = str(value).strip().lower().replace(" ", "_")
    return choice(_STATUS_ALIASES.get(raw, raw), TASK_STATUSES, "task status")


def register_pms_tools(
    registry: ToolRegistry, *, session: AsyncSession, pms: ProjectService
) -> None:
    from app.modules.hello_guy_ai.engine.domain_tools import FunctionalAgentTool

    profiles = CustomerProfileService(session)

    def _today() -> date:
        return datetime.now(local_tz()).date()

    async def _visible(actor: AuthenticatedPrincipal) -> list[Project]:
        # shortcut: lookups and reports cover the 100 newest visible projects; page past that.
        page = await pms.list_projects(
            actor=actor, params=PageParams(page=1, page_size=MAX_PAGE_SIZE)
        )
        return list(page.items)

    async def _project(ref: Any, actor: AuthenticatedPrincipal) -> Project:
        raw = ref_text(ref, "project")
        if raw.isdigit():
            try:
                return await pms.get_project(int(raw), actor)
            except ProjectNotFoundError:
                pass
        rows = [p for p in await _visible(actor) if raw.lower() in p.name.lower()]
        return pick(rows, raw, "project", lambda p: p.name)

    async def _task(ref: Any, actor: AuthenticatedPrincipal, project_ref: Any = None) -> Task:
        raw = ref_text(ref, "task")
        if raw.isdigit():
            try:
                return (await pms.get_task(int(raw), actor))[0]
            except TaskNotFoundError:
                pass
        projects = [await _project(project_ref, actor)] if project_ref else await _visible(actor)
        tasks, _ = await pms.all_work([p.id for p in projects])
        rows = [t for t in tasks if raw.lower() in t.title.lower()]
        open_rows = [t for t in rows if t.status in _OPEN]
        if len(rows) > 1 and len(open_rows) == 1:
            return open_rows[0]
        return pick(rows, raw, "task", lambda t: t.title, lambda t: f"{t.title} ({t.status})")

    async def _milestone(ref: Any, project_id: int, actor: AuthenticatedPrincipal) -> Milestone:
        raw = ref_text(ref, "milestone")
        milestones = await pms.list_milestones(project_id, actor)
        by_id = [m for m in milestones if raw.isdigit() and m.id == int(raw)]
        rows = by_id or [m for m in milestones if raw.lower() in m.title.lower()]
        return pick(rows, raw, "milestone", lambda m: m.title)

    def _task_row(
        t: Task, people: dict[int, str], names: dict[int, str], today: date
    ) -> dict[str, Any]:
        return {
            "id": t.id,
            "title": t.title,
            "project_id": t.project_id,
            "project": names.get(t.project_id, ""),
            "status": t.status,
            "priority": t.priority,
            "assignee": people.get(t.assignee_id) if t.assignee_id else None,
            "due_date": _iso(t.due_date),
            "late": bool(t.due_date and t.due_date < today and t.status in _OPEN),
            "milestone_id": t.milestone_id,
            "parent_id": t.parent_id,
        }

    async def _summaries(projects: list[Project]) -> list[dict[str, Any]]:
        today = _today()
        tasks, _ = await pms.all_work([p.id for p in projects])
        customers = await profiles.names_for({p.customer_id for p in projects if p.customer_id})
        out: list[dict[str, Any]] = []
        for p in projects:
            tr = track([t for t in tasks if t.project_id == p.id], today)
            out.append(
                {
                    "id": p.id,
                    "name": p.name,
                    "status": p.status,
                    "health": p.health,
                    "customer": customers.get(p.customer_id) if p.customer_id else None,
                    "start_date": _iso(p.start_date),
                    "due_date": _iso(p.due_date),
                    "progress_pct": tr.pct,
                    "tasks_total": tr.total,
                    "tasks_done": tr.done,
                    "tasks_late": len(tr.late),
                    "due_next_7_days": len(tr.due_soon),
                    "url": f"/projects/{p.id}/overview",
                }
            )
        return out

    # ---- Projects ------------------------------------------------------------

    async def _list_projects(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx)
        projects = await _visible(actor)
        if _given(args, "status"):
            wanted = choice(args["status"], PROJECT_STATUSES, "project status")
            projects = [p for p in projects if p.status == wanted]
        query = str(args.get("query") or "").strip().lower()
        if query:
            projects = [p for p in projects if query in p.name.lower()]
        if _given(args, "customer"):
            customer = await find_customer(session, args["customer"])
            projects = [p for p in projects if p.customer_id == customer.id]
        return ToolResult(ok=True, data=await _summaries(projects))

    async def _project_health(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx)
        ref = args.get("project") or args.get("project_id")
        if ref and str(ref) != "0":
            projects = [await _project(ref, actor)]
        else:
            projects = [p for p in await _visible(actor) if p.status in ("active", "on_hold")]
        rank = {"delayed": 0, "at_risk": 1}
        rows = sorted(await _summaries(projects), key=lambda r: rank.get(r["health"], 2))
        return ToolResult(ok=True, data=rows)

    async def _get_project(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx)
        p = await _project(args.get("project") or args.get("project_id"), actor)
        tasks = await pms.list_tasks(p.id, actor)
        milestones = await pms.list_milestones(p.id, actor)
        people = await pms.people()
        today = _today()
        tr = track(tasks, today)
        names = {p.id: p.name}
        real = [t for t in tasks if not t.is_group and t.status != "cancelled"]
        customer = await profiles.names_for({p.customer_id} if p.customer_id else set())
        deal = await find_deal(session, p.opportunity_id) if p.opportunity_id else None
        members = await pms.member_ids(p.id)
        return ToolResult(
            ok=True,
            data={
                "id": p.id,
                "name": p.name,
                "description": p.description[:1500],
                "status": p.status,
                "health": p.health,
                "start_date": _iso(p.start_date),
                "due_date": _iso(p.due_date),
                "budget": str(p.budget),
                "customer": (
                    {"id": p.customer_id, "name": customer.get(p.customer_id)}
                    if p.customer_id
                    else None
                ),
                "deal": {"id": deal.id, "title": deal.title, "status": deal.status}
                if deal
                else None,
                "owner": people.get(p.owner_id) if p.owner_id else None,
                "members": [people.get(uid, f"user {uid}") for uid in members],
                "progress_pct": tr.pct,
                "tasks_by_status": tr.by_status,
                "hours_expected": str(tr.hours_expected),
                "hours_spent": str(tr.hours_spent),
                "late_tasks": [_task_row(t, people, names, today) for t in tr.late[:15]],
                "due_next_7_days": [_task_row(t, people, names, today) for t in tr.due_soon[:15]],
                "workload": [
                    {
                        "person": people.get(uid, "?") if uid else "Unassigned",
                        "open": n,
                        "late": late,
                    }
                    for uid, n, late in tr.people
                ],
                "milestones": [
                    {
                        "id": m.id,
                        "title": m.title,
                        "due_date": _iso(m.due_date),
                        "done": m.done,
                        "tasks_done": sum(
                            t.status == "done" for t in real if t.milestone_id == m.id
                        ),
                        "tasks_total": sum(t.milestone_id == m.id for t in real),
                    }
                    for m in milestones
                ],
                "tasks": [
                    {**_task_row(t, people, names, today), "is_heading": t.is_group}
                    for t in tasks[:80]
                ],
                "url": f"/projects/{p.id}/overview",
            },
        )

    async def _create_project(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        name = str(args.get("name") or "").strip()[:200]
        if not name:
            raise ValueError("Project name is required.")
        twin = next((p for p in await _visible(actor) if p.name.lower() == name.lower()), None)
        if twin is not None:
            return ToolResult(
                ok=True,
                data={
                    "id": twin.id,
                    "name": twin.name,
                    "already_existed": True,
                    "note": "A project with this name already exists; nothing new was created.",
                },
            )
        deal = await find_deal(session, args["deal"]) if _given(args, "deal") else None
        customer_id = deal.customer_id if deal else None
        if customer_id is None and _given(args, "customer"):
            customer_id = (await find_customer(session, args["customer"])).id
        project = await pms.create_project(
            name=name,
            description=str(args.get("description") or ""),
            customer_id=customer_id,
            opportunity_id=deal.id if deal else None,
            budget=_money(args.get("budget") or 0, "budget"),
            start_date=parse_date(args.get("start_date")),
            due_date=parse_date(args.get("due_date")),
            owner_id=actor.user_id,
        )
        milestones = []
        for item in list(args.get("milestones") or [])[:30]:
            title = str(item.get("title") if isinstance(item, dict) else item).strip()[:200]
            if title:
                due = parse_date(item.get("due_date")) if isinstance(item, dict) else None
                ms = await pms.add_milestone(
                    project_id=project.id, title=title, due_date=due, actor=actor
                )
                milestones.append({"id": ms.id, "title": ms.title})
        return ToolResult(
            ok=True,
            data={
                "id": project.id,
                "name": project.name,
                "status": project.status,
                "customer_id": project.customer_id,
                "deal_id": project.opportunity_id,
                "milestones": milestones,
                "url": f"/projects/{project.id}/overview",
            },
        )

    async def _update_project(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        p = await _project(args.get("project") or args.get("project_id"), actor)
        status = p.status
        if _given(args, "status"):
            raw = str(args["status"]).strip().lower().replace(" ", "_")
            aliases = {"done": "completed", "complete": "completed", "paused": "on_hold"}
            status = choice(aliases.get(raw, raw), PROJECT_STATUSES, "project status")
        customer_id = p.customer_id
        if _given(args, "customer"):
            customer_id = (await find_customer(session, args["customer"])).id
        await pms.edit_project(
            p.id,
            actor=actor,
            name=str(args.get("name") or p.name),
            description=str(args["description"]) if _given(args, "description") else p.description,
            status=status,
            budget=_money(args["budget"], "budget") if _given(args, "budget") else p.budget,
            customer_id=customer_id,
            start_date=parse_date(args["start_date"])
            if _given(args, "start_date")
            else p.start_date,
            due_date=parse_date(args["due_date"]) if _given(args, "due_date") else p.due_date,
        )
        return ToolResult(ok=True, data=(await _summaries([p]))[0])

    async def _set_member(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        p = await _project(args.get("project") or args.get("project_id"), actor)
        user = await find_user(session, args.get("person"), ctx)
        member = not bool(args.get("remove"))
        await pms.set_member(p.id, user.id, member=member, actor=actor)
        return ToolResult(
            ok=True,
            data={"project": p.name, "person": user.full_name or user.username, "member": member},
        )

    async def _list_team_members(ctx: ToolContext, _args: dict[str, Any]) -> ToolResult:
        await acting_user(session, ctx)
        return ToolResult(
            ok=True, data=[{"id": uid, "name": name} for uid, name in (await pms.people()).items()]
        )

    # ---- Tasks ---------------------------------------------------------------

    async def _list_tasks(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx)
        ref = args.get("project") or args.get("project_id")
        projects = [await _project(ref, actor)] if ref else await _visible(actor)
        names = {p.id: p.name for p in projects}
        tasks, _ = await pms.all_work(list(names))
        tasks = [t for t in tasks if not t.is_group]
        if _given(args, "status"):
            wanted = _task_status(args["status"])
            tasks = [t for t in tasks if t.status == wanted]
        elif not args.get("include_done"):
            tasks = [t for t in tasks if t.status in _OPEN]
        if _given(args, "assignee"):
            if str(args["assignee"]).strip().lower() in _CLEAR:
                tasks = [t for t in tasks if t.assignee_id is None]
            else:
                user = await find_user(session, args["assignee"], ctx)
                tasks = [t for t in tasks if t.assignee_id == user.id]
        today = _today()
        if args.get("overdue_only"):
            tasks = [t for t in tasks if t.due_date and t.due_date < today and t.status in _OPEN]
        if _given(args, "due_within_days"):
            horizon = today + timedelta(days=int(args["due_within_days"]))
            tasks = [t for t in tasks if t.due_date and t.due_date <= horizon]
        tasks.sort(key=lambda t: (t.due_date or date.max, t.id))
        limit = max(1, min(int(args.get("limit") or 50), 100))
        people = await pms.people()
        return ToolResult(
            ok=True,
            data={
                "total": len(tasks),
                "tasks": [_task_row(t, people, names, today) for t in tasks[:limit]],
            },
        )

    async def _create_task(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        p = await _project(args.get("project") or args.get("project_id"), actor)
        title = str(args.get("title") or "").strip()[:240]
        if not title:
            raise ValueError("Task title is required.")
        twin = next(
            (
                t
                for t in await pms.list_tasks(p.id, actor)
                if t.title.lower() == title.lower() and t.status in _OPEN
            ),
            None,
        )
        if twin is not None:
            return ToolResult(
                ok=True,
                data={
                    "id": twin.id,
                    "title": twin.title,
                    "already_existed": True,
                    "note": "This open task already exists in the project; nothing was added.",
                },
            )
        assignee = (
            await find_user(session, args["assignee"], ctx) if _given(args, "assignee") else None
        )
        if assignee and assignee.id != p.owner_id and assignee.id not in await pms.member_ids(p.id):
            # Whoever gets a task must be able to open its project.
            await pms.set_member(p.id, assignee.id, member=True, actor=actor)
        parent = (
            await _task(args["parent_task"], actor, p.id) if _given(args, "parent_task") else None
        )
        milestone = (
            await _milestone(args["milestone"], p.id, actor) if _given(args, "milestone") else None
        )
        task = await pms.create_task(
            project_id=p.id,
            title=title,
            actor=actor,
            description=str(args.get("description") or ""),
            parent_id=parent.id if parent else None,
            milestone_id=milestone.id if milestone else (parent.milestone_id if parent else None),
            priority=choice(args.get("priority") or "medium", TASK_PRIORITIES, "priority"),
            assignee_id=assignee.id if assignee else None,
            due_date=parse_date(args.get("due_date")),
            expected_hours=_money(args.get("expected_hours") or 4, "expected hours"),
        )
        return ToolResult(
            ok=True,
            data={
                "id": task.id,
                "title": task.title,
                "status": task.status,
                "project": p.name,
                "assignee": (assignee.full_name or assignee.username) if assignee else None,
                "due_date": _iso(task.due_date),
                "url": f"/projects/tasks/{task.id}",
            },
        )

    async def _update_task(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        task = await _task(args.get("task") or args.get("task_id"), actor, args.get("project"))
        edits = ("title", "description", "priority", "due_date", "assignee", "milestone")
        if any(_given(args, k) for k in (*edits, "expected_hours")):
            assignee_id = task.assignee_id
            if _given(args, "assignee"):
                assignee_id = (
                    None
                    if str(args["assignee"]).strip().lower() in _CLEAR
                    else (await find_user(session, args["assignee"], ctx)).id
                )
            milestone_id = task.milestone_id
            if _given(args, "milestone"):
                milestone_id = (
                    None
                    if str(args["milestone"]).strip().lower() in _CLEAR
                    else (await _milestone(args["milestone"], task.project_id, actor)).id
                )
            await pms.edit_task(
                task.id,
                actor=actor,
                title=str(args.get("title") or task.title)[:240],
                description=(
                    str(args["description"]) if _given(args, "description") else task.description
                ),
                priority=(
                    choice(args["priority"], TASK_PRIORITIES, "priority")
                    if _given(args, "priority")
                    else task.priority
                ),
                due_date=parse_date(args["due_date"])
                if _given(args, "due_date")
                else task.due_date,
                expected_hours=(
                    _money(args["expected_hours"], "expected hours")
                    if _given(args, "expected_hours")
                    else task.expected_hours
                ),
                milestone_id=milestone_id,
                assignee_id=assignee_id,
            )
        if _given(args, "status"):
            task = await pms.update_task(task.id, actor=actor, status=_task_status(args["status"]))
        people = await pms.people()
        return ToolResult(ok=True, data=_task_row(task, people, {}, _today()))

    async def _log_time(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        task = await _task(args.get("task") or args.get("task_id"), actor, args.get("project"))
        hours = _money(args.get("hours"), "hours")
        if not Decimal("0") < hours <= Decimal("24"):
            raise ValueError("Hours must be more than 0 and at most 24.")
        entry = await pms.log_time(
            task_id=task.id,
            hours=hours,
            note=str(args.get("note") or "")[:1000],
            logged_date=parse_date(args.get("date")) or _today(),
            actor=actor,
        )
        return ToolResult(
            ok=True,
            data={
                "time_log_id": entry.id,
                "task": task.title,
                "hours": str(entry.hours),
                "task_hours_total": str(task.actual_hours),
            },
        )

    # ---- Milestones ----------------------------------------------------------

    async def _add_milestones(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        p = await _project(args.get("project") or args.get("project_id"), actor)
        existing = {m.title.lower() for m in await pms.list_milestones(p.id, actor)}
        created: list[dict[str, Any]] = []
        for item in list(args.get("milestones") or [])[:30]:
            title = str(item.get("title") if isinstance(item, dict) else item).strip()[:200]
            if not title or title.lower() in existing:
                continue
            due = parse_date(item.get("due_date")) if isinstance(item, dict) else None
            ms = await pms.add_milestone(project_id=p.id, title=title, due_date=due, actor=actor)
            existing.add(title.lower())
            created.append({"id": ms.id, "title": ms.title, "due_date": _iso(ms.due_date)})
        return ToolResult(ok=True, data={"project": p.name, "created": created})

    async def _update_milestone(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        ref = ref_text(args.get("milestone"), "milestone")
        if _given(args, "project"):
            ms = await _milestone(ref, (await _project(args["project"], actor)).id, actor)
        elif ref.isdigit() and (found := await session.get(Milestone, int(ref))) is not None:
            await pms.get_project(found.project_id, actor)  # visibility check
            ms = found
        else:
            raise ValueError("Say which project this milestone is in, or pass the milestone id.")
        if _given(args, "title") or _given(args, "due_date"):
            ms = await pms.edit_milestone(
                ms.id,
                title=str(args.get("title") or ms.title),
                due_date=parse_date(args["due_date"]) if _given(args, "due_date") else ms.due_date,
                actor=actor,
            )
        if _given(args, "done"):
            ms = await pms.set_milestone_done(ms.id, done=bool(args["done"]), actor=actor)
        return ToolResult(
            ok=True,
            data={"id": ms.id, "title": ms.title, "due_date": _iso(ms.due_date), "done": ms.done},
        )

    project = {"type": "string", "description": "Project id or name"}
    task = {"type": "string", "description": "Task id or title"}
    person = {"type": "string", "description": "Team member id, name or 'me'"}
    day = {"type": "string", "description": "YYYY-MM-DD ('none' clears it)"}

    def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": required or []}

    specs: list[tuple[str, str, dict[str, Any], Any]] = [
        (
            "list_projects",
            "List projects you can see with health, progress, late tasks and due dates.",
            _obj(
                {
                    "status": {"type": "string", "enum": list(PROJECT_STATUSES)},
                    "query": {"type": "string", "description": "Part of the project name"},
                    "customer": {"type": "string", "description": "Customer id or name"},
                }
            ),
            _list_projects,
        ),
        (
            "project_health",
            "Health report (delayed/at_risk first) for one project or all active projects.",
            _obj({"project": project}),
            _project_health,
        ),
        (
            "get_project",
            "Full project detail: members, milestones, tasks, late work and who is overloaded.",
            _obj({"project": project}, ["project"]),
            _get_project,
        ),
        (
            "create_project",
            "Create a project (optionally from a won deal, which links its customer) "
            "with optional milestones. Returns the existing one if the name is taken.",
            _obj(
                {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "deal": {"type": "string", "description": "Deal id, reference or title"},
                    "customer": {"type": "string", "description": "Customer id or name"},
                    "start_date": day,
                    "due_date": day,
                    "budget": {"type": "number"},
                    "milestones": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"title": {"type": "string"}, "due_date": day},
                        },
                    },
                },
                ["name"],
            ),
            _create_project,
        ),
        (
            "update_project",
            "Change a project's name, description, status, dates, budget or customer.",
            _obj(
                {
                    "project": project,
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "status": {"type": "string", "enum": list(PROJECT_STATUSES)},
                    "start_date": day,
                    "due_date": day,
                    "budget": {"type": "number"},
                    "customer": {"type": "string"},
                },
                ["project"],
            ),
            _update_project,
        ),
        (
            "set_project_member",
            "Add (or with remove=true, remove) a team member on a project.",
            _obj(
                {"project": project, "person": person, "remove": {"type": "boolean"}},
                ["project", "person"],
            ),
            _set_member,
        ),
        (
            "list_team_members",
            "List team members who can own or be assigned tasks.",
            _obj({}),
            _list_team_members,
        ),
        (
            "list_tasks",
            "List tasks across your projects. Open tasks only unless status or include_done. "
            "Filter by project, assignee ('me', a name, or 'unassigned'), overdue, due soon.",
            _obj(
                {
                    "project": project,
                    "status": {"type": "string", "enum": list(TASK_STATUSES)},
                    "assignee": person,
                    "overdue_only": {"type": "boolean"},
                    "due_within_days": {"type": "integer"},
                    "include_done": {"type": "boolean"},
                    "limit": {"type": "integer"},
                }
            ),
            _list_tasks,
        ),
        (
            "create_task",
            "Create a task in a project, optionally assigned, dated, under a milestone or as a "
            "subtask. Returns the existing one if the same open task is already there.",
            _obj(
                {
                    "project": project,
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string", "enum": list(TASK_PRIORITIES)},
                    "due_date": day,
                    "assignee": person,
                    "milestone": {"type": "string", "description": "Milestone id or title"},
                    "parent_task": {"type": "string", "description": "Parent task id or title"},
                    "expected_hours": {"type": "number"},
                },
                ["project", "title"],
            ),
            _create_task,
        ),
        (
            "update_task",
            "Change a task: status (open/working/review/done/cancelled), priority, title, "
            "description, due date, assignee or milestone. Only the fields you pass change.",
            _obj(
                {
                    "task": task,
                    "project": project,
                    "status": {"type": "string", "enum": list(TASK_STATUSES)},
                    "priority": {"type": "string", "enum": list(TASK_PRIORITIES)},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "due_date": day,
                    "assignee": person,
                    "milestone": {"type": "string"},
                    "expected_hours": {"type": "number"},
                },
                ["task"],
            ),
            _update_task,
        ),
        (
            "log_time",
            "Log hours worked on a task (date defaults to today).",
            _obj(
                {
                    "task": task,
                    "project": project,
                    "hours": {"type": "number"},
                    "note": {"type": "string"},
                    "date": day,
                },
                ["task", "hours"],
            ),
            _log_time,
        ),
        (
            "add_milestones",
            "Add milestones to a project (titles already there are skipped).",
            _obj(
                {
                    "project": project,
                    "milestones": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"title": {"type": "string"}, "due_date": day},
                            "required": ["title"],
                        },
                    },
                },
                ["project", "milestones"],
            ),
            _add_milestones,
        ),
        (
            "update_milestone",
            "Rename, re-date, or mark a milestone done / not done.",
            _obj(
                {
                    "milestone": {"type": "string", "description": "Milestone id or title"},
                    "project": project,
                    "title": {"type": "string"},
                    "due_date": day,
                    "done": {"type": "boolean"},
                },
                ["milestone"],
            ),
            _update_milestone,
        ),
    ]
    for name, desc, schema, fn in specs:
        registry.register(
            FunctionalAgentTool(name=name, description=desc, parameters_schema=schema, handler=fn)
        )
