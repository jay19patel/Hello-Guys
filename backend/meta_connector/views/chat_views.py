"""Meta → Chats: the WhatsApp / Instagram / Messenger conversations list. One chat opens on the contact page."""

from django.db.models import Q

from meta_connector.models import Contact, Message
from meta_connector.roles import VIEWER
from meta_connector.views.log_views import FilteredListView


class ChatListView(FilteredListView):
    """Meta → Chats: WhatsApp / Instagram / Messenger conversations and who answers each (AI, Waiting, a person)."""
    role = VIEWER
    template_name = "dashboard/chats.html"
    context_object_name = "rows"
    filters = ("q", "account", "show")

    def get_queryset(self):
        from django.db.models import CharField, Exists, OuterRef, Subquery, Value
        from django.db.models.functions import Cast, Concat

        from hello_guy_ai.models import Thread

        # the contact's AI conversation thread: "<platform>:<account id>:<user id>" (ai_reply.thread_key)
        key = Concat("platform_account__platform", Value(":"), Cast("platform_account_id", CharField()), Value(":"),
                     "platform_user_id", output_field=CharField())
        thread = Thread.objects.filter(external_id=OuterRef("thread_key"))
        last = Message.objects.filter(contact=OuterRef("pk")).exclude(message_type=Message.TYPE_COMMENT).order_by("-created_at")
        qs = self.by_account(Contact.objects.select_related("platform_account")).annotate(thread_key=key).filter(
            Exists(Message.objects.filter(contact=OuterRef("pk"), direction=Message.DIRECTION_INCOMING)
                   .exclude(message_type=Message.TYPE_COMMENT))).annotate(
            last_text=Subquery(last.values("message_text")[:1]), last_at=Subquery(last.values("created_at")[:1]))
        if q := self.param("q"):
            qs = qs.filter(Q(name__icontains=q) | Q(username__icontains=q) | Q(phone__icontains=q))
        show = self.param("show") or "waiting"
        if show == "waiting":
            qs = qs.filter(Exists(thread.filter(needs_human=True)))
        elif show == "team":
            qs = qs.filter(Exists(thread.filter(human_mode=True)))
        elif show == "mine":
            qs = qs.filter(Exists(thread.filter(human_mode=True, handled_by=self.request.user)))
        return qs.order_by("-last_at")

    def get_context_data(self, **kwargs):
        from hello_guy_ai.models import Thread
        from meta_connector.ai_reply import ai_state

        ctx = super().get_context_data(**kwargs)
        ctx["f"]["show"] = ctx["f"]["show"] or "waiting"
        threads = {t.external_id: t for t in Thread.objects.filter(
            external_id__in=[c.thread_key for c in ctx["rows"]]).select_related("handled_by")}
        for contact in ctx["rows"]:
            contact.thread = threads.get(contact.thread_key)
            contact.state = ai_state(contact, contact.thread)
        return ctx
