"""Idempotent demo seeder populating CRM, PMS, Workspace Ops, and Omnichannel Inbox."""

from __future__ import annotations

import asyncio
import logging
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import structlog
from app.core.config import get_settings
from app.core.database import create_session_factory, create_sqlite_engine
from app.modules.auth_identity.models.user import User
from app.modules.channels.models.channel_models import (
    ChannelAccount,
    ChannelContact,
    ChannelMessage,
    PendingAIReply,
)
from app.modules.crm.models.crm_models import (
    Activity,
    Customer,
    CustomerFact,
    Meeting,
    Opportunity,
    Service,
)
from app.modules.pms.models.pms_models import Milestone, Project, Task
from app.modules.workspace_ops.models.brief import Brief, BriefCategory
from app.modules.workspace_ops.models.followup import FollowUp, FollowUpChannel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = structlog.get_logger(__name__)


async def _get_owner_id(session: AsyncSession) -> int | None:
    user = (
        await session.execute(select(User).order_by(User.id.asc()).limit(1))
    ).scalar_one_or_none()
    return user.id if user else None


async def _seed_crm(session: AsyncSession, owner_id: int | None) -> dict[str, int]:
    """Seed CRM services, customers, facts, opportunities, activities, and meetings."""
    services_map: dict[str, Service] = {}
    for name in (
        "AI Agents & Automation",
        "WhatsApp & Voice Bots",
        "Custom SaaS & FastAPI",
        "Creative Studio & Growth",
    ):
        svc = (
            await session.execute(select(Service).where(Service.name == name))
        ).scalar_one_or_none()
        if svc is None:
            svc = Service(name=name, is_active=True)
            session.add(svc)
            await session.flush()
        services_map[name] = svc

    customers_spec = [
        (
            "Aarav Mehta",
            "Mehta Logistics",
            "Founder",
            "aarav@mehtalogistics.in",
            "+91 98250 11223",
            "customer",
            "AI Receptionist + CRM",
        ),
        (
            "Priya Sharma",
            "Kaveri HealthTech",
            "COO",
            "priya@kaverihealth.in",
            "+91 98111 44556",
            "opportunity",
            "WhatsApp Patient Booking",
        ),
        (
            "Rohan Kapoor",
            "FinEdge Pay",
            "Head of Product",
            "rohan@finedgepay.com",
            "+91 99090 77889",
            "opportunity",
            "LiveKit Voice Support",
        ),
        (
            "Neha Desai",
            "DukaanCraft Studio",
            "Director",
            "neha@dukaancraft.in",
            "+91 97270 33445",
            "lead",
            "Omnichannel Inbox",
        ),
        (
            "Vikram Nair",
            "CloudPulse SaaS",
            "VP Engineering",
            "vikram@cloudpulse.io",
            "+1 415 555 0198",
            "customer",
            "FastAPI Modernization",
        ),
        (
            "Ananya Iyer",
            "Veda EdTech",
            "Growth Lead",
            "ananya@vedaedtech.in",
            "+91 98450 99001",
            "opportunity",
            "Reels & Video Engine",
        ),
    ]
    cust_ids: dict[str, int] = {}
    for name, company, title, email, phone, stage, notes in customers_spec:
        cust = (
            await session.execute(select(Customer).where(Customer.email == email))
        ).scalar_one_or_none()
        if cust is None:
            cust = Customer(
                name=name,
                company=company,
                job_title=title,
                email=email,
                phone=phone,
                lifecycle_stage=stage,
                notes=notes,
                source="demo_seed",
                owner_id=owner_id,
            )
            session.add(cust)
            await session.flush()
            session.add(
                CustomerFact(
                    customer_id=cust.id,
                    kind="talking_point",
                    text=f"Key interest: {notes} with Hindi + English voice/WhatsApp flow.",
                    importance=3,
                    key="primary_need",
                    added_by_ai=True,
                )
            )
        cust_ids[email] = cust.id

    opps_spec = [
        (
            "WhatsApp AI Receptionist Suite",
            "aarav@mehtalogistics.in",
            "WhatsApp & Voice Bots",
            Decimal("185000.00"),
            "INR",
            "won",
        ),
        (
            "LiveKit Multilingual Voice Agent",
            "rohan@finedgepay.com",
            "AI Agents & Automation",
            Decimal("260000.00"),
            "INR",
            "negotiation",
        ),
        (
            "Clinic Appointment Bot & CRM Sync",
            "priya@kaverihealth.in",
            "WhatsApp & Voice Bots",
            Decimal("140000.00"),
            "INR",
            "proposal",
        ),
        (
            "Django to FastAPI SaaS Migration",
            "vikram@cloudpulse.io",
            "Custom SaaS & FastAPI",
            Decimal("4800.00"),
            "USD",
            "won",
        ),
        (
            "Creative Studio Automated Reels Pack",
            "ananya@vedaedtech.in",
            "Creative Studio & Growth",
            Decimal("95000.00"),
            "INR",
            "qualified",
        ),
        (
            "Unified Meta & Telegram Support Desk",
            "neha@dukaancraft.in",
            "AI Agents & Automation",
            Decimal("115000.00"),
            "INR",
            "new",
        ),
    ]
    now = datetime.now(UTC)
    for idx, (title, email, svc_name, val, cur, status) in enumerate(opps_spec):
        opp = (
            await session.execute(select(Opportunity).where(Opportunity.title == title))
        ).scalar_one_or_none()
        if opp is None:
            opp = Opportunity(
                customer_id=cust_ids[email],
                service_id=services_map[svc_name].id,
                title=title,
                details=f"Full implementation scope for {title}.",
                estimated_value=val,
                won_value=val if status == "won" else None,
                currency=cur,
                status=status,
                assigned_to_id=owner_id,
                expected_close_date=date.today() + timedelta(days=5 + idx * 4),
            )
            session.add(opp)
            await session.flush()
            session.add(
                Activity(
                    customer_id=cust_ids[email],
                    opportunity_id=opp.id,
                    kind="note",
                    body=f"Discovery call completed; stage moved to {status}.",
                    created_by_id=owner_id,
                )
            )

    meetings_spec = [
        (
            "FinEdge LiveKit Voice Architecture Review",
            "rohan@finedgepay.com",
            now + timedelta(hours=3),
            "scheduled",
        ),
        (
            "Kaveri HealthTech Proposal Walkthrough",
            "priya@kaverihealth.in",
            now + timedelta(days=1, hours=2),
            "scheduled",
        ),
        (
            "Mehta Logistics Production Go-Live",
            "aarav@mehtalogistics.in",
            now - timedelta(days=2),
            "completed",
        ),
    ]
    for title, email, start_dt, status in meetings_spec:
        mtg = (
            await session.execute(select(Meeting).where(Meeting.title == title))
        ).scalar_one_or_none()
        if mtg is None:
            session.add(
                Meeting(
                    title=title,
                    description=f"Sync with {email}",
                    customer_id=cust_ids[email],
                    start_at=start_dt,
                    end_at=start_dt + timedelta(minutes=30),
                    attendees_json=[email],
                    organizer_id=owner_id,
                    status=status,
                    meet_url="https://meet.google.com/hello-guys-demo",
                )
            )
    return cust_ids


async def _seed_pms(session: AsyncSession, owner_id: int | None, cust_ids: dict[str, int]) -> None:
    """Seed PMS delivery projects, milestones, and tasks."""
    projects_spec = [
        (
            "Mehta WhatsApp AI Receptionist",
            "aarav@mehtalogistics.in",
            "active",
            "on_track",
            Decimal("185000.00"),
            [
                (
                    "Webhook & Lead Capture",
                    True,
                    [("Connect WhatsApp Cloud webhook", "done", "high", Decimal("6.0"))],
                ),
                (
                    "Hindi Voice + FAQ RAG",
                    False,
                    [
                        ("Sync CMS knowledge base", "done", "medium", Decimal("4.0")),
                        ("Deploy LiveKit bilingual prompt", "in_progress", "high", Decimal("8.0")),
                    ],
                ),
            ],
        ),
        (
            "CloudPulse FastAPI Migration",
            "vikram@cloudpulse.io",
            "active",
            "on_track",
            Decimal("4800.00"),
            [
                (
                    "Core API & Auth Parity",
                    True,
                    [("Implement JWT + Argon2 RBAC", "done", "high", Decimal("10.0"))],
                ),
                (
                    "Background Workers & Cutover",
                    False,
                    [
                        ("Configure arq Redis cron sweeps", "review", "medium", Decimal("6.0")),
                        ("Load test SSE run streaming", "open", "medium", Decimal("5.0")),
                    ],
                ),
            ],
        ),
        (
            "Kaveri Patient Scheduling Hub",
            "priya@kaverihealth.in",
            "planning",
            "at_risk",
            Decimal("140000.00"),
            [
                (
                    "Doctor Calendar Sync",
                    False,
                    [
                        ("Wire Google Calendar OAuth", "in_progress", "high", Decimal("7.0")),
                        ("Add clinic reminder SMS", "open", "low", Decimal("4.0")),
                    ],
                ),
            ],
        ),
        (
            "Veda Automated Video Engine",
            "ananya@vedaedtech.in",
            "completed",
            "on_track",
            Decimal("95000.00"),
            [
                (
                    "HyperFrames & Remotion Pack",
                    True,
                    [("Render Hindi & English sample pack", "done", "high", Decimal("12.0"))],
                ),
            ],
        ),
    ]
    today = date.today()
    for p_idx, (name, email, status, health, budget, milestones) in enumerate(projects_spec):
        proj = (
            await session.execute(select(Project).where(Project.name == name))
        ).scalar_one_or_none()
        if proj is not None:
            continue
        proj = Project(
            name=name,
            description=f"Agency delivery project for {name}.",
            status=status,
            health=health,
            owner_id=owner_id,
            customer_id=cust_ids.get(email),
            budget=budget,
            start_date=today - timedelta(days=14 + p_idx * 5),
            due_date=today + timedelta(days=14 + p_idx * 7),
        )
        session.add(proj)
        await session.flush()
        for m_idx, (m_title, m_done, tasks) in enumerate(milestones):
            ms = Milestone(
                project_id=proj.id,
                title=m_title,
                due_date=today + timedelta(days=5 + m_idx * 7),
                done=m_done,
            )
            session.add(ms)
            await session.flush()
            for t_idx, (t_title, t_status, t_prio, hrs) in enumerate(tasks):
                session.add(
                    Task(
                        project_id=proj.id,
                        milestone_id=ms.id,
                        title=t_title,
                        status=t_status,
                        priority=t_prio,
                        assignee_id=owner_id,
                        due_date=today + timedelta(days=2 + t_idx * 3),
                        expected_hours=hrs,
                        actual_hours=hrs if t_status == "done" else Decimal("2.50"),
                    )
                )


async def _seed_ops_and_channels(session: AsyncSession, owner_id: int | None) -> None:
    """Seed follow-ups, briefs, and omnichannel inbox samples."""
    chan = (
        await session.execute(select(FollowUpChannel).where(FollowUpChannel.slug == "whatsapp"))
    ).scalar_one_or_none()
    if chan is None:
        chan = FollowUpChannel(
            name="WhatsApp",
            slug="whatsapp",
            icon="message-circle",
            color="#10b981",
            created_by_id=owner_id,
        )
        session.add(chan)
        await session.flush()

    now = datetime.now(UTC)
    followups = [
        (
            "Call Rohan Kapoor — FinEdge LiveKit Voice sign-off",
            "high",
            "meeting",
            now + timedelta(hours=2),
            "pending",
        ),
        (
            "Kal shaam 5pm Priya ko clinic bot proposal bhejna hai",
            "urgent",
            "whatsapp",
            now + timedelta(hours=5),
            "pending",
        ),
        (
            "Review Veda Creative Studio rendered pack #1",
            "normal",
            "todo",
            now + timedelta(days=1),
            "pending",
        ),
        (
            "Confirm CloudPulse production DNS cutover",
            "high",
            "email",
            now - timedelta(days=1),
            "done",
        ),
    ]
    for title, prio, kind, due_at, status in followups:
        exists = (
            await session.execute(select(FollowUp).where(FollowUp.title == title))
        ).scalar_one_or_none()
        if exists is None:
            session.add(
                FollowUp(
                    title=title,
                    note="Seeded agency workflow reminder",
                    kind=kind,
                    channel_id=chan.id,
                    due_at=due_at,
                    priority=prio,
                    status=status,
                    assigned_to_id=owner_id,
                    created_by_id=owner_id,
                    related_label="CRM / Studio",
                    related_url="/crm",
                )
            )

    cat = (
        await session.execute(select(BriefCategory).where(BriefCategory.slug == "daily-digest"))
    ).scalar_one_or_none()
    if cat is None:
        cat = BriefCategory(name="Daily Digest", slug="daily-digest", created_by_id=owner_id)
        session.add(cat)
        await session.flush()

    brief = (
        await session.execute(select(Brief).where(Brief.title == "Executive Agency Pipeline Brief"))
    ).scalar_one_or_none()
    if brief is None:
        session.add(
            Brief(
                title="Executive Agency Pipeline Brief",
                category_id=cat.id,
                source="ai",
                app_scope="workspace",
                agent_id="ops_analyst",
                summary=(
                    "2 deals won (INR 1.85L + $4.8K), 1 Creative Studio pack rendered to done, "
                    "and 3 pending high-priority follow-ups."
                ),
                key_points_json=[
                    "FinEdge Pay LiveKit bilingual deal at negotiation stage.",
                    "Creative Studio Asset #1 rendered cleanly (long + short MP4 + slide deck).",
                ],
                next_plan_json=[
                    "Send Kaveri HealthTech proposal",
                    "Run FinEdge architecture review",
                ],
                brief_date=date.today(),
                status="reviewed",
                for_user_id=owner_id,
                created_by_id=owner_id,
            )
        )

    acct = (
        await session.execute(
            select(ChannelAccount).where(ChannelAccount.external_account_id == "wa-demo-001")
        )
    ).scalar_one_or_none()
    if acct is None:
        acct = ChannelAccount(
            platform="whatsapp",
            name="Hello-Guys Official WhatsApp",
            external_account_id="wa-demo-001",
            ai_auto_reply=True,
            ai_require_approval=True,
            agent_id="website_assistant",
        )
        session.add(acct)
        await session.flush()
        contact = ChannelContact(
            account_id=acct.id,
            external_user_id="919825011223",
            name="Aarav Mehta",
            phone="+919825011223",
        )
        session.add(contact)
        await session.flush()
        inbound = ChannelMessage(
            account_id=acct.id,
            contact_id=contact.id,
            external_message_id="msg-demo-in-1",
            direction="incoming",
            text=(
                "Namaste, kya aap log Hindi + English AI voice agent aur CRM integration "
                "setup karte hain?"
            ),
            status="received",
        )
        session.add(inbound)
        await session.flush()
        session.add(
            PendingAIReply(
                account_id=acct.id,
                contact_id=contact.id,
                inbound_message_id=inbound.id,
                suggested_text=(
                    "Namaste Aarav! Haan bilkul — hum realtime Hindi/English AI voice agents ke "
                    "saath full CRM, Google Meet, aur WhatsApp automation setup karte hain."
                ),
                status="pending",
            )
        )


async def seed_all() -> None:
    """Seed realistic CRM, PMS, Workspace Ops, and Omnichannel demo records."""
    settings = get_settings()
    settings.ensure_sqlite_parent_dir()
    engine = create_sqlite_engine(
        settings.database_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
    )
    sf = create_session_factory(engine)
    async with sf() as session:
        owner_id = await _get_owner_id(session)
        cust_ids = await _seed_crm(session, owner_id)
        await _seed_pms(session, owner_id, cust_ids)
        await _seed_ops_and_channels(session, owner_id)
        await session.commit()
        logger.info("workspace_demo_seeded", customers=len(cust_ids))
    await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(seed_all())
