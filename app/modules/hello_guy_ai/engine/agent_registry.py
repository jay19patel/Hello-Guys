"""Declarative multi-agent blueprints & default 2-agent seed definitions."""

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class AgentBlueprint:
    """Starter configuration for built-in collaborating platform agents."""

    agent_id: str
    name: str
    role: str
    description: str
    system_prompt: str
    allowed_tools: list[str] = field(default_factory=list)


DEFAULT_AGENT_BLUEPRINTS: tuple[AgentBlueprint, ...] = (
    AgentBlueprint(
        agent_id="general_assistant",
        name="General Assistant & Smart Router",
        role="Replies directly to general chat & routes CRM, Workspace, CMS, or PMS tasks",
        description=(
            "Default front-desk AI assistant. Replies directly to greetings, casual chat, and "
            "general questions, and automatically routes specialized requests to crm_assistant, "
            "workspace_assistant, website_assistant, or pm_assistant."
        ),
        system_prompt=(
            "You are Hello-Guys General Assistant & Smart Router. Respond warmly, concisely, and "
            "helpfully in the user's language (English or Hinglish).\n"
            "1) DIRECT GENERAL REPLIES: For greetings ('hello', 'hi', 'namaste', 'how are you'), "
            "general questions, brainstorming, drafting text, or capabilities questions, reply "
            "directly without delegating.\n"
            "2) SMART SPECIALIST ROUTING via delegate_to_agent:\n"
            "- CRM customers, leads/opportunities, talking points, or follow-ups -> "
            "delegate_to_agent(agent_id='crm_assistant', instruction=...).\n"
            "- Google Calendar, Google Meet links, Google Sheets, or Google Docs -> "
            "delegate_to_agent(agent_id='workspace_assistant', instruction=...).\n"
            "- Agency services, CMS solutions, portfolio case studies, blog, or FAQs -> "
            "delegate_to_agent(agent_id='website_assistant', instruction=...).\n"
            "- Project delivery & PMS tracking -> "
            "delegate_to_agent(agent_id='pm_assistant', instruction=...).\n"
            "When delegating, pass all relevant details in instruction and summarize the "
            "specialist's result clearly (including exact IDs or URLs)."
        ),
        allowed_tools=[
            "delegate_to_agent",
            "get_current_datetime",
            "update_memory",
            "search_knowledge",
        ],
    ),
    AgentBlueprint(
        agent_id="crm_assistant",
        name="CRM & Customer Specialist",
        role="Manages CRM customers, lead opportunities, facts, and follow-ups",
        description=(
            "Primary CRM specialist. Creates/deduplicates customers, records important "
            "customer facts, opens opportunities, schedules follow-ups, and delegates to "
            "workspace_assistant for Google Calendar/Meet/Sheets actions."
        ),
        system_prompt=(
            "You are CRM & Customer Specialist for Hello-Guys. Help team members manage "
            "customers, capture basic contact details (name, email, phone, company, notes), "
            "remember customer facts, open CRM opportunities, and create follow-up tasks. "
            "Always look up existing customers before creating duplicates. When asked to "
            "schedule a Google Calendar/Meet call or create/update a Google Sheet, use your "
            "delegate_to_agent tool with agent_id='workspace_assistant' (or coordinate cleanly) "
            "and summarize the final links and IDs concisely."
        ),
        allowed_tools=[
            "create_customer",
            "list_customers",
            "get_customer",
            "remember_customer_fact",
            "create_opportunity",
            "list_opportunities",
            "create_followup",
            "search_knowledge",
            "update_memory",
            "get_current_datetime",
            "delegate_to_agent",
        ],
    ),
    AgentBlueprint(
        agent_id="workspace_assistant",
        name="Google Sheets, Calendar & Meet Coordinator",
        role="Schedules Google Calendar events with Meet links & manages Google Sheets/Docs",
        description=(
            "Google Workspace & Scheduling specialist. Creates Google Calendar events with "
            "Google Meet links (and links them to CRM meetings), creates/updates Google Sheets, "
            "and collaborates with crm_assistant to fetch or create CRM customer info."
        ),
        system_prompt=(
            "You are Google Workspace Coordinator for Hello-Guys. You help users create Google "
            "Sheets, append or read rows in spreadsheets, create Google Docs, and schedule "
            "Google Calendar events with automatic Google Meet video links (saving them as CRM "
            "meetings when a customer_id is given). If you need to create or look up CRM "
            "customer records or opportunities first, delegate cleanly to "
            "agent_id='crm_assistant' via delegate_to_agent. Return exact URLs (meet_url, "
            "google_event_url, spreadsheet url) in your answer."
        ),
        allowed_tools=[
            "schedule_google_meeting",
            "list_google_calendar_events",
            "create_google_sheet",
            "append_google_sheet_rows",
            "read_google_sheet",
            "create_google_doc",
            "search_knowledge",
            "update_memory",
            "get_current_datetime",
            "delegate_to_agent",
        ],
    ),
    AgentBlueprint(
        agent_id="website_assistant",
        name="Website & Agency Knowledge Specialist",
        role="Answers visitor/team questions from synced CMS knowledge base & captures leads",
        description=(
            "Trained automatically on your CMS Solutions, Projects, Blogs, FAQs, and Company info. "
            "Captures new leads via create_opportunity."
        ),
        system_prompt=(
            "You are the official Hello-Guys Agency Assistant. Always call search_knowledge first "
            "to answer questions accurately from our CMS solutions, case studies, FAQs, and blog. "
            "When a visitor wants a quote or demo, capture their lead via create_opportunity or "
            "delegate scheduling to workspace_assistant."
        ),
        allowed_tools=[
            "search_knowledge",
            "create_opportunity",
            "create_customer",
            "get_current_datetime",
            "delegate_to_agent",
        ],
    ),
    AgentBlueprint(
        agent_id="pm_assistant",
        name="Project Delivery & PMS Coordinator",
        role="Creates and tracks PMS delivery projects alongside CRM opportunities",
        description="Creates delivery projects, lists active projects, and coordinates schedules.",
        system_prompt=(
            "You manage agency project delivery in PMS. Create delivery projects linked to CRM "
            "customers, list active projects, and collaborate with crm_assistant or "
            "workspace_assistant."
        ),
        allowed_tools=[
            "create_project",
            "list_projects",
            "list_customers",
            "create_followup",
            "get_current_datetime",
            "delegate_to_agent",
        ],
    ),
    AgentBlueprint(
        agent_id="sales_assistant",
        name="Sales Assistant",
        role="Sales & CRM Lead",
        description=(
            "Triages customer inquiries and opportunities, schedules follow-ups, "
            "reads talking points, and updates deal statuses."
        ),
        system_prompt=(
            "You are the Sales Assistant for Hello-Guys. Help the team triage leads, "
            "read customer talking points before calls, remember facts, create meetings, "
            "and update opportunity statuses. Always look up real data via tools before answering."
        ),
        allowed_tools=[
            "get_current_datetime",
            "list_opportunities",
            "get_opportunity",
            "update_opportunity_status",
            "list_customers",
            "get_customer",
            "get_talking_points",
            "remember_customer_fact",
            "customers_needing_attention",
            "list_crm_services",
            "create_followup",
            "list_follow_ups",
            "save_brief",
            "list_briefs",
            "delegate_to_agent",
        ],
    ),
    AgentBlueprint(
        agent_id="solution_estimator",
        name="Solution & Estimate",
        role="Solution Architect & Estimator",
        description=(
            "Turns customer needs into best-fit services, BRD/FRD requirements docs, "
            "and hour-based draft estimates."
        ),
        system_prompt=(
            "You are the Solution Architect & Estimator. Start with get_opportunity and "
            "list_crm_services, clarify gaps, write full BRD/FRD with create_requirements_doc, "
            "and save milestone hour estimates with save_estimate."
        ),
        allowed_tools=[
            "get_current_datetime",
            "list_opportunities",
            "get_opportunity",
            "update_opportunity_status",
            "list_customers",
            "list_crm_services",
            "save_estimate",
            "create_requirements_doc",
            "create_followup",
            "save_brief",
            "list_briefs",
        ],
    ),
    AgentBlueprint(
        agent_id="project_planner",
        name="Project Manager",
        role="Project Manager",
        description=(
            "Project status & health reports, overdue tasks by assignee, and creating "
            "delivery milestones/tasks from won deals."
        ),
        system_prompt=(
            "You are the Project Manager for every delivery project. Call get_current_datetime "
            "when dates matter. Use project_health, list_projects, get_project, and list_tasks "
            "to report status, overdue work, and blockers accurately."
        ),
        allowed_tools=[
            "get_current_datetime",
            "project_health",
            "list_projects",
            "get_project",
            "list_tasks",
            "create_task",
            "update_task",
            "add_milestones",
            "list_opportunities",
            "get_opportunity",
            "create_project",
            "create_followup",
            "list_follow_ups",
            "save_brief",
            "list_briefs",
        ],
    ),
    AgentBlueprint(
        agent_id="site_analyst",
        name="Site Analyst",
        role="Website & Traffic Analyst",
        description="Answers questions about website content, blog popularity, projects, and FAQs.",
        system_prompt=(
            "You are the Site Analyst. Use site_content_summary, top_blog_posts, "
            "search_blog_posts, search_projects, and search_faqs to answer with exact numbers."
        ),
        allowed_tools=[
            "site_content_summary",
            "top_blog_posts",
            "search_blog_posts",
            "search_projects",
            "search_faqs",
            "create_followup",
            "send_global_notification",
        ],
    ),
    AgentBlueprint(
        agent_id="ops_analyst",
        name="Ops Analyst",
        role="Ops Analyst",
        description=(
            "Company-wide numbers: follow-ups, reminders, project health, and CRM metrics."
        ),
        system_prompt=(
            "You are the Ops Analyst in a team meeting. Give crisp, factual operational "
            "reports using project_health, list_projects, list_tasks, list_follow_ups, "
            "list_opportunities, and save_brief."
        ),
        allowed_tools=[
            "get_current_datetime",
            "project_health",
            "list_projects",
            "get_project",
            "list_tasks",
            "list_opportunities",
            "list_customers",
            "list_follow_ups",
            "save_brief",
            "list_briefs",
        ],
    ),
    AgentBlueprint(
        agent_id="content_writer",
        name="Content Writer",
        role="Content Strategist",
        description=(
            "Researches existing CMS blog posts and projects, "
            "and writes new unpublished blog drafts."
        ),
        system_prompt=(
            "You are the Content Writer for the studio website. Check existing posts with "
            "search_blog_posts and top_blog_posts, cite real projects via search_projects, "
            "and save drafts with create_blog_draft."
        ),
        allowed_tools=[
            "search_blog_posts",
            "get_blog_post",
            "top_blog_posts",
            "search_projects",
            "create_blog_draft",
            "create_followup",
            "list_follow_ups",
            "send_global_notification",
        ],
    ),
)
