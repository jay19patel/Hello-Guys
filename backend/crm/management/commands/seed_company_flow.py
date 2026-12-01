"""One complete, linked example of the company flow, every stage filled in the way the agents would:

WhatsApp lead → Customer (email + mobile) → Opportunity → discovery Meeting (done, with outcome) → Estimate
(Proposal, accepted) → Won → Payment milestones → Project with dated milestones (+ one example subtask)
→ Follow-up → upcoming review Meeting (auto prep brief) → Opportunity & Project briefs.

python manage.py seed_company_flow   # safe to run again: skips if the example customer exists
"""

from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core import briefs, follow_ups
from crm import services
from crm.models import Meeting, Opportunity, PaymentMilestone, Proposal, Service, Source
from pms.models import Task

EMAIL = "rahul@patelpharma.example"


class Command(BaseCommand):
    help = "Create one complete lead-to-project example linked across CRM, PMS, follow-ups and briefs"

    @transaction.atomic
    def handle(self, *args, **options):
        if services.match_customer(email=EMAIL):
            self.stdout.write("Example flow already exists (customer %s). Nothing to do." % EMAIL)
            return
        me = services.default_staff_assignee()
        now, today = timezone.now(), timezone.localdate()

        # 1. Lead from WhatsApp: the website/WhatsApp/Instagram agent collects name, email, mobile, need
        opp = services.create_opportunity(
            name="Rahul Patel", email=EMAIL, phone="+919812345699", company="Patel Pharma Distributors",
            title="Distributor ordering portal + ERPNext stock sync",
            details=("Wants retailers to place orders online and see live stock from ERPNext. ~120 retailers, "
                     "2 warehouses. Budget around 4-5 lakh. Needs go-live before the April season."),
            services_list=list(Service.objects.filter(name__in=["ERPNext Implementation", "Custom Frappe Apps"])),
            source=Source.WHATSAPP, form_type="WhatsApp Bot", default_followup=False,
        )
        customer = opp.customer
        opp.assigned_to = me
        opp.expected_close_date = today + timedelta(days=7)
        opp.save(update_fields=["assigned_to", "expected_close_date", "updated_at"])
        services.set_status(opp, Opportunity.Status.CONTACTED, user=me, note="Called on WhatsApp, booked discovery call")

        # 2. Discovery meeting (done) with the outcome the next agents read
        start = now - timedelta(days=3)
        Meeting.objects.create(
            title="Discovery call · Patel Pharma", customer=customer, opportunity=opp, organizer=me,
            start_at=start, end_at=start + timedelta(minutes=45), attendees=[EMAIL], status=Meeting.Status.DONE,
            description="Current ordering process\nERPNext version & hosting\nRetailer login & pricing tiers\nTimeline",
            outcome=("ERPNext v15 on Frappe Cloud. Retailers order by phone today; 3 price lists. Needs: retailer "
                     "login, catalogue with live stock, cart, order → Sales Order in ERPNext, order status. "
                     "Open: payment gateway (Razorpay?) and SMS notifications — Rahul to confirm."),
        )
        services.set_status(opp, Opportunity.Status.QUALIFIED, user=me, note="Scope clear after discovery call")

        # 3. Estimate (what the Solution & Estimate agent saves), then accepted
        items = [("Discovery & BRD/FRD", 16), ("UI design (portal)", 24), ("Retailer login, catalogue & stock", 60),
                 ("Cart, orders → ERPNext Sales Order", 56), ("Testing & UAT", 24), ("Deployment & handover", 12),
                 ("Buffer (15%)", 28)]
        rate = Decimal("1500")
        total = sum(Decimal(h) * rate for _, h in items)
        prop = services.add_proposal(
            opportunity=opp, title=f"Estimate · {opp.title}", amount=total, valid_until=today + timedelta(days=15),
            notes="\n".join(f"- {t}: {h}h × {rate} = {h * rate:,.0f}" for t, h in items)
                  + "\n\nAssumptions:\nERPNext API access provided by client. Payment gateway & SMS excluded.",
            mark_sent=True, user=me,
        )
        services.update_proposal_status(prop, Proposal.Status.ACCEPTED, user=me)
        services.set_status(opp, Opportunity.Status.WON, user=me, won_value=total, note="Proposal accepted")

        # 4. Payment milestones (40/40/20)
        for title, pct, days in (("Advance 40%", 40, 0), ("UAT sign-off 40%", 40, 35), ("Go-live 20%", 20, 50)):
            services.add_payment_milestone(
                opportunity=opp, title=title, amount=(total * pct / 100).quantize(Decimal("1")),
                due_date=today + timedelta(days=days), user=me,
                status=PaymentMilestone.Status.PAID if days == 0 else PaymentMilestone.Status.PENDING,
            )

        # 5. Project with dated milestones (what the Project Planner agent creates); the team adds subtasks
        plan = [("Requirements sign-off (BRD/FRD)", 16, 5), ("UI design approved", 24, 12),
                ("Catalogue & live stock", 60, 24), ("Ordering → ERPNext", 56, 34), ("UAT & go-live", 64, 50)]
        project = services.convert_opportunity_to_project(opp, user=me, milestones=[
            {"title": t, "hours": Decimal(h), "due_date": today + timedelta(days=d),
             "description": f"Milestone {i} of {len(plan)}"} for i, (t, h, d) in enumerate(plan, start=1)
        ])
        first = project.tasks.filter(parent=None).order_by("pk").first()
        Task.objects.create(project=project, parent=first, title="Write FRD from discovery notes", assignee=me,
                            due_date=today + timedelta(days=2), expected_hours=Decimal("6"), status=Task.Status.WORKING)

        # 6. Follow-up on the open question, and the next review meeting (gets an automatic prep brief)
        follow_ups.schedule_follow_up(
            title="Rahul: confirm Razorpay + SMS provider", due_at=now + timedelta(days=1), channel="WhatsApp",
            assigned_to=me, created_by=me, customer=customer, opportunity=opp, related_label=customer.name,
            notify_now=False,
        )
        review = now.replace(hour=11, minute=0, second=0, microsecond=0) + timedelta(days=5)
        Meeting.objects.create(
            title="BRD/FRD review · Patel Pharma", customer=customer, opportunity=opp, organizer=me,
            start_at=review, end_at=review + timedelta(minutes=45), attendees=[EMAIL],
            description="Walk through BRD/FRD\nConfirm payment gateway\nAgree UI design date",
        )
        briefs.create_opportunity_brief(opp, user=me)
        briefs.create_project_brief(project, user=me)

        self.stdout.write(self.style.SUCCESS(
            f"Created {customer.name} → {opp.reference} (won ₹{total:,.0f}) → project #{project.pk} "
            f"with {len(plan)} milestones, 2 meetings, 3 payment milestones, 1 follow-up, briefs."
        ))
