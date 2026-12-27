"""Idempotent seed script populating CMS Studio & Public data and syncing AI Knowledge Base."""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.core.database import create_session_factory, create_sqlite_engine
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.cms.models.cms_models import (
    FAQ,
    AboutBlock,
    AboutStat,
    BlogPost,
    Project,
    Solution,
    TechSkill,
    Testimonial,
    WorkflowStep,
)
from app.modules.cms.repositories.cms_repository import (
    AboutRepository,
    BlogRepository,
    CatalogRepository,
    SiteSettingsRepository,
)
from app.modules.cms.services.knowledge_sync import CmsKnowledgeSyncService
from app.shared.text_utils import slugify
from sqlalchemy import select

SOLUTIONS: list[dict[str, object]] = [
    {
        "title": "AI Sales & Support Agents",
        "summary": (
            "Multi-agent conversational assistants trained on your CMS knowledge base "
            "with tool calling and human handoff."
        ),
        "description": (
            "Deploy autonomous sales qualification and Tier-1 support agents across Web Chat, "
            "WhatsApp, and Instagram with instant escalation to human staff."
        ),
        "tech_stack": ["FastAPI", "OpenAI / Gemini", "SQLite RAG", "SSE Streaming"],
    },
    {
        "title": "Omnichannel Inbox & Meta Automation",
        "summary": (
            "Unified inbox combining WhatsApp Business, Instagram DMs, Facebook Messenger, "
            "and Telegram with AI reply approvals."
        ),
        "description": (
            "Centralize every customer thread in one workspace with webhook replay, keyword "
            "auto-rules, and human-in-the-loop AI draft approvals."
        ),
        "tech_stack": ["Meta Graph API", "Telegram Bot API", "Redis", "Next.js 15"],
    },
    {
        "title": "CRM Pipeline & Hinglish Follow-ups",
        "summary": (
            "Natural-language follow-up tracking in English & Hinglish paired with CRM "
            "opportunities, Google Meet, and milestone billing."
        ),
        "description": (
            "Capture tasks like 'kal shaam urgent call Ravi' with automatic date/priority "
            "parsing, Google Calendar sync, and INR/USD payment milestone tracking."
        ),
        "tech_stack": ["Next.js", "Tailwind CSS v4", "Google Workspace API", "arq Workers"],
    },
    {
        "title": "Custom SaaS & Agency OS Engineering",
        "summary": (
            "End-to-end product architecture, Bento Grid dashboards, and scalable backend "
            "APIs built for high-velocity teams."
        ),
        "description": (
            "From UI/UX design systems to clean modular backends, we ship production SaaS "
            "platforms with strict RBAC, audit logs, and automated testing."
        ),
        "tech_stack": ["React 19", "TypeScript", "FastAPI", "SQLAlchemy Async"],
    },
]

FAQS: list[dict[str, str]] = [
    {
        "question": "How does CMS data sync with the AI Knowledge Base?",
        "answer": (
            "Every published Solution, Project case study, FAQ, Blog article, and Brand Setting "
            "is automatically chunked and indexed into the 'company-public' SQLite knowledge "
            "base so AI agents always answer with up-to-date facts."
        ),
    },
    {
        "question": "Does Hello Guys support both English and Hinglish follow-ups?",
        "answer": (
            "Yes. The quick-add parser understands natural phrases in both English and Hinglish "
            "(for example, 'kal shaam urgent call Ravi') and extracts due times and priority."
        ),
    },
    {
        "question": "Can our team review AI replies before sending on WhatsApp or Instagram?",
        "answer": (
            "Yes. Enable 'AI Require Approval' on any channel account to queue suggested AI "
            "replies in the Channels & Approvals desk before dispatching to customers."
        ),
    },
    {
        "question": "What Google Workspace integrations are included out of the box?",
        "answer": (
            "Hello Guys integrates via OAuth2 PKCE with Google Calendar, automatic Google Meet "
            "link generation for CRM meetings, Google Sheets row sync, and Google Drive sharing."
        ),
    },
    {
        "question": "How are user permissions enforced across the platform?",
        "answer": (
            "Role-Based Access Control (Admin, Agent, Viewer) restricts background job triggers, "
            "LLM API key settings, and mutations while keeping read-only views safe for Viewers."
        ),
    },
    # Dummy visitor questions so the website chat demo has something real to answer from.
    {
        "question": "How much does a WhatsApp or website AI chatbot cost?",
        "answer": (
            "A WhatsApp or website AI chatbot trained on your services and FAQs starts at "
            "INR 25,000 one-time setup plus INR 4,000 per month for hosting and support. "
            "Bigger builds with CRM, bookings or payments are quoted after a free call."
        ),
    },
    {
        "question": "How long does a project usually take?",
        "answer": (
            "A chatbot or landing page takes 1 to 2 weeks. A custom CRM, dashboard or SaaS MVP "
            "takes 4 to 8 weeks. You get a working demo every week."
        ),
    },
    {
        "question": "How do we start working together?",
        "answer": (
            "Book a free 30-minute call, share what you need, and we send a fixed quote with "
            "milestones within 2 working days. Work starts after a 40% advance."
        ),
    },
    {
        "question": "What are your payment terms?",
        "answer": (
            "40% advance to start, 40% when the demo is approved and 20% at launch. "
            "We accept UPI, bank transfer and cards; international clients can pay in USD."
        ),
    },
    {
        "question": "Do you work with clients outside India?",
        "answer": (
            "Yes. We are based in Gujarat, India and work with clients in India, the UAE, "
            "the UK and the US. Calls happen on Google Meet in your time zone."
        ),
    },
    {
        "question": "Can I book a call with your team?",
        "answer": (
            "Yes. Share your name, phone or email and a good time in this chat, and the team "
            "confirms a Google Meet slot. Calls are free and take about 30 minutes."
        ),
    },
    {
        "question": "Do you give support after launch?",
        "answer": (
            "Every project includes 30 days of free fixes. After that, monthly support plans "
            "start at INR 4,000 and cover hosting, small changes and priority replies."
        ),
    },
    {
        "question": "Kya aap Hindi ya Hinglish mein chatbot bana sakte ho?",
        "answer": (
            "Haan. Bots English, Hindi, Hinglish aur Gujarati samajhte hain aur usi language "
            "mein reply karte hain. Clinics, coaching classes aur shops ke liye booking bots "
            "bhi banate hain."
        ),
    },
]

BLOG_POSTS: list[dict[str, object]] = [
    {
        "title": "Designing a Bento Grid SaaS Dashboard for High-Density Agency Operations",
        "excerpt": (
            "How asymmetric Bento Grid sizing, role-adaptive widgets, and restrained "
            "Slate/Indigo tokens reduce cognitive load for agency teams."
        ),
        "content": (
            "Modern agency consoles juggle follow-ups, live customer chats, meetings, and "
            "background workers. By organizing the workspace into an asymmetric 12-column "
            "Bento Grid, high-priority execution hubs occupy 7x2 footprints while supporting "
            "telemetry and quick actions remain scannable at a glance."
        ),
        "tags": ["design-system", "bento-grid", "saas-ui"],
        "views_count": 342,
        "likes_count": 28,
    },
    {
        "title": "Connecting Your CMS Directly to Multi-Agent RAG Without Vector DB Overhead",
        "excerpt": (
            "Why SQLite-backed chunking and instant studio sync keep AI agent responses "
            "accurate for SMB and agency teams."
        ),
        "content": (
            "Instead of maintaining a separate vector cluster for modest knowledge bases, "
            "Hello Guys chunks published CMS records directly into SQLite on every mutation "
            "and via manual sync, giving AI agents deterministic access to pricing and FAQs."
        ),
        "tags": ["ai-agents", "rag", "fastapi"],
        "views_count": 219,
        "likes_count": 19,
    },
    {
        "title": "Human-in-the-Loop Omnichannel Support: WhatsApp, Instagram & Live Web Chat",
        "excerpt": (
            "Balancing AI speed with human judgment using confidence thresholds, approval "
            "queues, and instant agent takeover."
        ),
        "content": (
            "Customers expect instant replies on WhatsApp and Instagram, while sensitive billing "
            "or custom scope questions benefit from human review. Our unified inbox combines "
            "live handoffs with one-click AI draft approvals."
        ),
        "tags": ["omnichannel", "whatsapp", "customer-support"],
        "views_count": 184,
        "likes_count": 15,
    },
    {
        "title": "Automating Google Meet & Payment Milestones from CRM Opportunities",
        "excerpt": (
            "Eliminate manual spreadsheet updates by linking CRM deal stages directly to "
            "Calendar invites and INR/USD billing milestones."
        ),
        "content": (
            "Every won deal in Hello Guys can trigger project onboarding in PMS, schedule "
            "kickoff Google Meet sessions automatically, and track collected vs. overdue "
            "payment milestones in real time."
        ),
        "tags": ["crm", "google-workspace", "automation"],
        "views_count": 127,
        "likes_count": 11,
    },
]

PROJECTS: list[dict[str, object]] = [
    {
        "title": "Acme Retail Omnichannel AI Desk",
        "client_name": "Acme Retail Pvt. Ltd.",
        "summary": (
            "Unified WhatsApp + Web Chat AI triage handling 1,200+ monthly inquiries "
            "with CRM lead capture."
        ),
        "challenge": (
            "Support agents were losing high-intent WhatsApp leads across disconnected "
            "phones and spreadsheets."
        ),
        "solution_text": (
            "Deployed Hello Guys Unified Inbox with Meta Cloud webhooks, AI draft approvals, "
            "and automatic CRM opportunity creation."
        ),
        "results": "64% faster first-response time and 2.3x increase in booked Google Meet demos.",
        "technologies": ["FastAPI", "WhatsApp Cloud API", "Next.js", "Redis"],
        "featured": True,
    },
    {
        "title": "FinServe Automated Follow-up & Billing Console",
        "client_name": "FinServe Advisory",
        "summary": (
            "Hinglish NLP follow-up tracking and INR milestone billing console for a "
            "15-person advisory team."
        ),
        "challenge": (
            "Account managers missed renewal calls and lacked visibility into overdue "
            "invoice milestones."
        ),
        "solution_text": (
            "Implemented scheduled arq follow-up sweeps, SSE live notifications, and "
            "CRM analytics dashboards."
        ),
        "results": "92% on-time follow-up completion rate within the first 30 days.",
        "technologies": ["Python", "SQLAlchemy", "arq", "Tailwind CSS"],
        "featured": True,
    },
    {
        "title": "NovaCraft SaaS Content & Knowledge Hub",
        "client_name": "NovaCraft Labs",
        "summary": (
            "CMS-driven product documentation and blog synced automatically into "
            "customer-facing AI agents."
        ),
        "challenge": (
            "AI support answers frequently drifted out of sync with newly launched "
            "features and pricing."
        ),
        "solution_text": (
            "Connected Hello Guys CMS Studio to the 'company-public' knowledge base with "
            "one-click RAG rebuilds."
        ),
        "results": "Zero stale pricing answers and 40% reduction in repetitive Tier-1 tickets.",
        "technologies": ["Next.js 15", "TypeScript", "SQLite RAG", "OpenAI"],
        "featured": False,
    },
]


async def seed() -> None:
    settings = get_settings()
    settings.ensure_sqlite_parent_dir()
    engine = create_sqlite_engine(
        settings.database_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
    )
    session_factory = create_session_factory(engine)

    try:
        uow = SQLAlchemyUnitOfWork(session_factory)
        async with uow:
            site_repo = SiteSettingsRepository(uow.session)
            about_repo = AboutRepository(uow.session)
            catalog_repo = CatalogRepository(uow.session)
            blog_repo = BlogRepository(uow.session)

            site = await site_repo.get_singleton()
            site.brand_name = "Hello Guys"
            site.tagline = "AI-First Agency OS, Multi-Agent CRM & Automation Studio"
            site.contact_email = "hello@helloguys.ai"
            site.phone_no_placeholder = "+91 98200 12345"
            site.social_links_json = {
                "github": "https://github.com/helloguys",
                "linkedin": "https://linkedin.com/company/helloguys",
            }
            site.chat_ai_replies = True
            site.maintenance_mode = False

            about = await about_repo.get_profile()
            about.headline = "Build, Automate & Scale Client Operations with Multi-Agent AI"
            about.bio = (
                "Hello Guys combines CRM pipelines, Hinglish-aware follow-ups, omnichannel "
                "messaging, project delivery, and CMS-powered AI agents in one workspace."
            )
            about.mission = (
                "Give lean agencies and SaaS teams enterprise operational leverage "
                "without tool sprawl."
            )

            if not await about_repo.list_stats():
                uow.session.add_all(
                    [
                        AboutStat(label="Active Automations", value="120+", order=1),
                        AboutStat(label="Avg AI Response", value="< 2.5s", order=2),
                        AboutStat(label="Channels Supported", value="5", order=3),
                    ]
                )
            if not await about_repo.list_blocks():
                uow.session.add_all(
                    [
                        AboutBlock(
                            title="Unified Operations",
                            body="CRM, PMS, Inbox, and Google Workspace share a single source.",
                            order=1,
                        ),
                        AboutBlock(
                            title="Built-In RAG Sync",
                            body="Every CMS update refreshes the AI knowledge base cleanly.",
                            order=2,
                        ),
                    ]
                )

            added_solutions = 0
            for idx, item in enumerate(SOLUTIONS, start=1):
                title = str(item["title"])
                slug = slugify(title)
                if await catalog_repo.get_solution_by_slug(slug) is None:
                    uow.session.add(
                        Solution(
                            title=title,
                            slug=slug,
                            summary=str(item["summary"]),
                            description=str(item["description"]),
                            tech_stack_json=list(item["tech_stack"]),  # type: ignore[arg-type]
                            order=idx,
                            is_active=True,
                        )
                    )
                    added_solutions += 1

            added_projects = 0
            for idx, item in enumerate(PROJECTS, start=1):
                title = str(item["title"])
                slug = slugify(title)
                if await catalog_repo.get_project_by_slug(slug) is None:
                    uow.session.add(
                        Project(
                            title=title,
                            slug=slug,
                            summary=str(item["summary"]),
                            client_name=str(item["client_name"]),
                            challenge=str(item["challenge"]),
                            solution_text=str(item["solution_text"]),
                            results=str(item["results"]),
                            technologies_json=list(item["technologies"]),  # type: ignore[arg-type]
                            featured=bool(item["featured"]),
                            order=idx,
                            is_active=True,
                        )
                    )
                    added_projects += 1

            existing_faq_qs = {f.question for f in await catalog_repo.list_faqs(active_only=False)}
            added_faqs = 0
            for idx, item in enumerate(FAQS, start=1):
                if item["question"] not in existing_faq_qs:
                    uow.session.add(
                        FAQ(
                            question=item["question"],
                            answer=item["answer"],
                            order=idx,
                            is_active=True,
                        )
                    )
                    added_faqs += 1

            added_blogs = 0
            for item in BLOG_POSTS:
                title = str(item["title"])
                slug = slugify(title)
                if await blog_repo.get_by_slug(slug) is None:
                    uow.session.add(
                        BlogPost(
                            title=title,
                            slug=slug,
                            excerpt=str(item["excerpt"]),
                            content=str(item["content"]),
                            tags_json=list(item["tags"]),  # type: ignore[arg-type]
                            views_count=int(item["views_count"]),  # type: ignore[arg-type]
                            likes_count=int(item["likes_count"]),  # type: ignore[arg-type]
                            is_published=True,
                            published_at=datetime.now(UTC),
                        )
                    )
                    added_blogs += 1

            if not await catalog_repo.list_skills(active_only=False):
                uow.session.add_all(
                    [
                        TechSkill(
                            name="Next.js 15 & React 19",
                            category="frontend",
                            proficiency=96,
                            order=1,
                        ),
                        TechSkill(
                            name="FastAPI & SQLAlchemy",
                            category="backend",
                            proficiency=98,
                            order=2,
                        ),
                        TechSkill(
                            name="Multi-Agent AI & RAG", category="ai", proficiency=94, order=3
                        ),
                        TechSkill(
                            name="Redis & arq Workers", category="infra", proficiency=92, order=4
                        ),
                    ]
                )
            if not await catalog_repo.list_testimonials(active_only=False):
                uow.session.add_all(
                    [
                        Testimonial(
                            client_name="Ravi Sharma",
                            company="Acme Retail",
                            quote="Hello Guys cut WhatsApp response time from hours to seconds.",
                            rating=5,
                            order=1,
                        ),
                        Testimonial(
                            client_name="Meera Nair",
                            company="FinServe Advisory",
                            quote="Hinglish follow-ups and Google Meet links transformed our team.",
                            rating=5,
                            order=2,
                        ),
                    ]
                )
            existing_steps = (await uow.session.execute(select(WorkflowStep))).scalars().all()
            if not existing_steps:
                uow.session.add_all(
                    [
                        WorkflowStep(
                            step_number=1,
                            title="Capture & Qualify",
                            description="Ingest leads from Web, WhatsApp, Instagram, and CRM.",
                            is_active=True,
                        ),
                        WorkflowStep(
                            step_number=2,
                            title="AI + Human Triage",
                            description="Draft AI replies backed by synced CMS knowledge.",
                            is_active=True,
                        ),
                        WorkflowStep(
                            step_number=3,
                            title="Deliver & Track",
                            description="Run PMS projects, Google Meet demos, and billing.",
                            is_active=True,
                        ),
                    ]
                )

            await uow.commit()

            kb_sync = CmsKnowledgeSyncService(
                uow=uow,
                session=uow.session,
                site_repo=site_repo,
                about_repo=about_repo,
                catalog_repo=catalog_repo,
                blog_repo=blog_repo,
            )
            synced_docs = await kb_sync.sync_company_knowledge()

        print(
            f"CMS seed complete: +{added_solutions} solutions, +{added_projects} projects, "
            f"+{added_faqs} FAQs, +{added_blogs} blog posts. "
            f"Synced {synced_docs} docs to 'company-public' KB."
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
