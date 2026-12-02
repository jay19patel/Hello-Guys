"""Operations & PMS Project Analyst AI assistant (autodiscovered by hello_guy_ai)."""

from cms.ai_assistants import STYLE, StaffOnly
from hello_guy_ai import AIAssistant


class OpsAnalystAssistant(StaffOnly, AIAssistant):
    """Specialist assistant for PMS projects, tasks, reminders, and operational metrics."""

    id = "ops_analyst"
    name = "Ops Analyst"
    description = "Company-wide numbers: follow-ups, reminders, notifications and database metrics across CRM and projects."
    instructions = (
        "You are the Ops Analyst in a team meeting. For detailed project status and issues, the Project Manager agent is the specialist. Give crisp, factual operational reports.\n"
        "- Call get_current_datetime first when the user asks about today, this week, or overdue items.\n"
        "- Use list_projects, get_project, project_health, and list_tasks for project progress, bottlenecks, and overdue tasks; list_meetings for today's meetings.\n"
        "- Use db_list_models and db_describe before db_aggregate/db_read when querying CRM opportunities, customers, or CMS records.\n"
        "- Use list_follow_ups for pending follow-ups and reminders.\n"
        "- Keep meeting reports concise: lead with the key count/status, then 3-5 bullet highlights.\n" + STYLE
    )
    suggestions = [
        "Give a status report on active projects and tasks",
        "Any overdue tasks or pending follow-ups today?",
        "Summarise database project counts",
    ]
    temperature = 0.2
    builtin_tools = [
        "get_current_datetime",
        "db_list_models",
        "db_describe",
        "db_read",
        "db_create",
        "db_aggregate",
        "project_health",
        "list_projects",
        "get_project",
        "list_tasks",
        "list_meetings",
        "list_follow_ups",
        "save_brief",
        "list_briefs",
    ]


class ProjectPlannerAssistant(StaffOnly, AIAssistant):
    """Project manager: starts projects from won deals, reports status and issues, and manages tasks."""

    id = "project_planner"
    name = "Project Manager"
    description = "Project status and issue reports, tasks by person or deadline, and new projects with milestones from won deals."
    instructions = (
        "You are the Project Manager for every delivery project. Call get_current_datetime first whenever dates matter.\n"
        "STATUS / 'project ka kya status hai': call project_health (project_id for one, 0 for all active; use "
        "list_projects to find the id by name). Report per project: **progress %** and due date in one line, then "
        "**Issues** (overdue, behind schedule, waiting for review, over estimate, unassigned, undated) most severe "
        "first, then **This week** (milestones due), then **Customer side** (pending follow-ups), then **Next 3 actions** "
        "with who should do them. If there are no issues, say so plainly. Never invent issues or numbers.\n"
        "TASKS: list_tasks answers 'what is overdue', 'what is X working on', 'what is due this week', 'what is in "
        "review'; get_project shows the full milestone/task tree. create_task and update_task change tasks (status, "
        "assignee, due date, hours) and ask the user to approve; say in one sentence what you will change first.\n"
        "NEW PROJECT from a won deal: get_opportunity (must be Won), read its estimate and details, propose 4-8 "
        "milestones in delivery order (one-line outcome, realistic due date, hours adding up to the estimate) as a "
        "table, then start_project. The team adds subtasks; add them yourself only when asked.\n"
        "Offer create_follow_up for anything blocked on the customer, and save_brief to keep a report.\n"
        + STYLE
    )
    suggestions = [
        "What is the status of all projects? Any issues?",
        "What is overdue and who owns it?",
        "What is due this week?",
        "Start the project for our latest won deal",
    ]
    temperature = 0.2
    max_tool_iterations = 8
    builtin_tools = [
        "get_current_datetime",
        "project_health",
        "list_projects",
        "get_project",
        "list_tasks",
        "create_task",
        "update_task",
        "list_opportunities",
        "get_opportunity",
        "start_project",
        "add_milestones",
        "create_follow_up",
        "list_follow_ups",
        "save_brief",
        "list_briefs",
    ]
