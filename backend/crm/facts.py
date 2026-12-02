"""Customer memory: talking points kept in sync by rules, plus facts people and AI agents add.

Rule facts carry a `key` (e.g. "delay:project:7"). `refresh_facts` creates or updates them while the cause
lasts and resolves them when it clears, so the list never piles up duplicates.
"""

import logging
from datetime import timedelta

from django.db.models import Max, Q
from django.urls import reverse
from django.utils import timezone

from core import notifications
from crm.models import Activity, Customer, CustomerFact, EmailMessage, Opportunity, PaymentMilestone

logger = logging.getLogger(__name__)

NO_REPLY_AFTER = 2  # done follow-ups since the customer's last message
STALE_DEAL_DAYS = 14
MOOD_DAYS = 30


def _last_inbound(customer: Customer):
    """When the customer last wrote to us (email or any chat channel)."""
    from meta_connector.models import Message as ChatMessage

    email_at = customer.emails.filter(direction=EmailMessage.Direction.INCOMING).aggregate(m=Max("sent_at"))["m"]
    chat_at = ChatMessage.objects.filter(
        contact__in=customer.contacts.all(), direction=ChatMessage.DIRECTION_INCOMING
    ).aggregate(m=Max("created_at"))["m"]
    return max((d for d in (email_at, chat_at) if d), default=None)


def rule_facts(customer: Customer) -> dict[str, dict]:
    """Facts the data says are true right now, keyed so they can be synced."""
    from core.models import FollowUp
    from pms.models import Project, Task

    today = timezone.localdate()
    now = timezone.now()
    customer_url = reverse("crm:customer", args=[customer.pk])
    facts: dict[str, dict] = {}

    last_in = _last_inbound(customer)
    done = customer.follow_ups.filter(status=FollowUp.Status.DONE)
    if last_in:
        done = done.filter(completed_at__gt=last_in)
    if (silent := done.count()) >= NO_REPLY_AFTER:
        since = f"since their last message on {timezone.localtime(last_in):%d %b}" if last_in else "and they have not replied yet"
        facts["no_reply"] = {
            "kind": CustomerFact.Kind.NO_REPLY, "importance": 3 if silent >= 3 else 2, "url": customer_url,
            "text": f"{silent} follow-ups done with no reply {since}. Try another channel or ask if the work is still on.",
        }

    for project in customer.pms_projects.exclude(status__in=[Project.Status.COMPLETED, Project.Status.CANCELLED]):
        late = project.tasks.filter(is_group=False, due_date__lt=today).exclude(
            status__in=[Task.Status.DONE, Task.Status.CANCELLED]).order_by("due_date")
        late_count = late.count()
        late_ms = project.milestones.filter(done=False, due_date__lt=today).order_by("due_date").first()
        parts = []
        if project.due_date and project.due_date < today:
            parts.append(f"was due {project.due_date:%d %b}")
        if late_ms:
            parts.append(f"milestone “{late_ms.title}” was due {late_ms.due_date:%d %b}")
        if late_count:
            oldest = late.first()
            parts.append(f"{late_count} task{'s' if late_count > 1 else ''} late, oldest “{oldest.title}” (due {oldest.due_date:%d %b})")
        if parts:
            facts[f"delay:project:{project.pk}"] = {
                "kind": CustomerFact.Kind.DELAY, "importance": 3, "url": reverse("pms:project", args=[project.pk]),
                "text": f"Project {project.name}: " + "; ".join(parts) + ". Share the new date before they ask.",
            }

    open_deals = list(customer.opportunities.filter(status__in=Opportunity.OPEN).order_by("-updated_at"))
    if open_deals:
        total = sum((o.estimated_value or 0) for o in open_deals)
        symbol = open_deals[0].currency_symbol
        names = ", ".join(o.title or o.reference for o in open_deals[:3])
        facts["pipeline"] = {
            "kind": CustomerFact.Kind.OPPORTUNITY, "importance": 1, "url": customer_url,
            "text": f"{len(open_deals)} open deal{'s' if len(open_deals) > 1 else ''}"
                    + (f" worth {symbol}{total:,.0f}" if total else "") + f": {names}.",
        }
    last_touch = dict(
        Activity.objects.filter(opportunity__in=open_deals).values_list("opportunity_id").annotate(m=Max("created_at"))
    )
    for opp in open_deals:
        touched = max(d for d in (opp.updated_at, last_touch.get(opp.pk)) if d)
        if (idle := (now - touched).days) >= STALE_DEAL_DAYS:
            facts[f"stale:opp:{opp.pk}"] = {
                "kind": CustomerFact.Kind.RISK, "importance": 2, "url": reverse("crm:opportunity", args=[opp.pk]),
                "text": f"Deal {opp.reference} ({opp.get_status_display()}) has had no activity for {idle} days.",
            }

    for pay in PaymentMilestone.objects.filter(
        opportunity__customer=customer, status=PaymentMilestone.Status.PENDING, due_date__lt=today
    ).select_related("opportunity"):
        facts[f"payment:{pay.pk}"] = {
            "kind": CustomerFact.Kind.PAYMENT, "importance": 3, "url": reverse("crm:opportunity", args=[pay.opportunity_id]),
            "text": f"Payment “{pay.title}” ({pay.currency} {pay.amount:,.0f}) was due {pay.due_date:%d %b} and is unpaid.",
        }

    mood = customer.emails.filter(
        direction=EmailMessage.Direction.INCOMING, sent_at__gte=now - timedelta(days=MOOD_DAYS)
    ).order_by("-sent_at").first()
    if mood and mood.sentiment in (EmailMessage.Sentiment.ANGRY, EmailMessage.Sentiment.SAD):
        facts["mood"] = {
            "kind": CustomerFact.Kind.SENTIMENT, "importance": 3, "url": customer_url,
            "text": f"Their last email ({timezone.localtime(mood.sent_at):%d %b}, “{mood.subject[:60]}”) sounded "
                    f"{mood.get_sentiment_display().lower()}. Start the next talk by addressing it.",
        }
    return facts


def refresh_facts(customer: Customer) -> int:
    """Sync rule facts for one customer. Returns how many new facts appeared."""
    wanted = rule_facts(customer)
    existing = {f.key: f for f in customer.facts.exclude(key="")}
    now = timezone.now()
    created = 0
    for key, data in wanted.items():
        fact = existing.get(key)
        if fact is None:
            fact = CustomerFact.objects.create(customer=customer, key=key, **data)
            created += 1
            if fact.importance >= 3 and customer.owner_id:
                notifications.notify(customer.owner, f"{customer.name}: {fact.get_kind_display()}", body=fact.text,
                                     url=reverse("crm:customer", args=[customer.pk]), category="crm", level="warning")
        elif fact.text != data["text"] or fact.importance != data["importance"]:
            # Something changed (e.g. another task slipped): show it again even if it was dismissed.
            CustomerFact.objects.filter(pk=fact.pk).update(**data, resolved_at=None, updated_at=now)
    CustomerFact.objects.filter(customer=customer, resolved_at__isnull=True).exclude(key="").exclude(
        key__in=list(wanted)).update(resolved_at=now)
    return created


def refresh_all_facts() -> int:
    """Daily job: every customer with something going on (open deal, live project, or a follow-up)."""
    created = 0
    busy = Customer.objects.filter(
        Q(opportunities__status__in=Opportunity.OPEN) | Q(pms_projects__status="active")
        | Q(follow_ups__isnull=False) | Q(facts__resolved_at__isnull=True, facts__key__gt="")
    ).distinct()
    for customer in busy.iterator():
        try:
            created += refresh_facts(customer)
        except Exception:  # one bad customer must not stop the rest
            logger.exception("Could not refresh facts for customer %s", customer.pk)
    return created


def talking_points(customer: Customer, limit: int = 8):
    return list(customer.facts.filter(resolved_at__isnull=True).order_by("-importance", "-updated_at")[:limit])


def add_fact(customer: Customer, text: str, *, kind: str = CustomerFact.Kind.NOTE, importance: int = 2,
             user=None, by_ai: bool = False, url: str = "") -> CustomerFact:
    return CustomerFact.objects.create(
        customer=customer, text=text.strip()[:400],
        kind=kind if kind in CustomerFact.Kind.values else CustomerFact.Kind.NOTE,
        importance=max(1, min(int(importance or 2), 3)), url=url[:300],
        created_by=user if getattr(user, "is_authenticated", False) else None, added_by_ai=by_ai,
    )
