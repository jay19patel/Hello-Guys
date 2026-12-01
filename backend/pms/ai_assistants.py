"""Operations & PMS Project Analyst AI assistant (autodiscovered by hello_guy_ai)."""

from cms.ai_assistants import STYLE, StaffOnly
from hello_guy_ai import AIAssistant


class OpsAnalystAssistant(StaffOnly, AIAssistant):
    """Specialist assistant for PMS projects, tasks, reminders, and operational metrics."""

    id = "ops_analyst"
    name = "Ops & Project Analyst"
    description = "Reports on active projects, task progress, reminders, notifications, and database metrics."
    instructions = (
        "You are the Ops & Project Analyst in a team meeting. Give crisp, factual operational reports.\n"
        "- Call get_current_datetime first when the user asks about today, this week, or overdue items.\n"
        "- Use db_list_models and db_describe to inspect PMS project/task models, then db_aggregate for counts "
        "and db_read for active records.\n"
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
        "list_follow_ups",
        "save_brief",
        "list_briefs",
    ]
