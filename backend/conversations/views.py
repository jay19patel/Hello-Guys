"""Inbox (every channel in one list), one website chat, and the one "open this chat" link for every channel."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.generic import DetailView, ListView

from conversations import services
from conversations.forms import ReplyForm
from core.roles import ADMIN, AGENT, VIEWER, RoleRequiredMixin, has_role
from core.safety import ActionsMixin, int_or
from hello_guy_ai.services import chat

PAGE_SIZE = 25


class ChatPageMixin(RoleRequiredMixin):
    """Viewer reads, Agent replies; what the templates need to hide controls."""
    role, edit_role = VIEWER, AGENT

    def get_context_data(self, **kwargs):
        user = self.request.user
        return super().get_context_data(can_edit=has_role(user, AGENT), is_admin=has_role(user, ADMIN), **kwargs)


CHANNELS = [  # (thread external_id prefix, label, icon, icon colour)
    ("web", "Website", "fa-solid fa-globe", "text-muted"),
    ("whatsapp", "WhatsApp", "fa-brands fa-whatsapp", "text-wa"),
    ("instagram", "Instagram", "fa-brands fa-instagram", "text-ig"),
    ("facebook", "Messenger", "fa-brands fa-facebook-messenger", "text-[#0084FF]"),
    ("telegram", "Telegram", "fa-brands fa-telegram", "text-[#229ED9]"),
]


class InboxView(ChatPageMixin, ListView):
    """Every customer conversation (website, WhatsApp, Instagram, Messenger, Telegram) in one list."""
    template_name = "conversations/inbox.html"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        from django.db.models import OuterRef, Q, Subquery

        from hello_guy_ai.models import Message

        g = self.request.GET
        qs = services.bot_threads().select_related("handled_by")
        if (channel := g.get("channel", "")) in dict((c[0], c) for c in CHANNELS):
            qs = qs.filter(external_id__startswith=f"{channel}:")
        show = g.get("show", "waiting")
        if show == "waiting":
            qs = qs.filter(needs_human=True)
        elif show == "mine":
            qs = qs.filter(human_mode=True, handled_by=self.request.user)
        elif show == "live":
            qs = qs.filter(human_mode=True)
        if q := g.get("q", "").strip():
            qs = qs.filter(Q(name__icontains=q) | Q(messages__content__icontains=q)).distinct()
        last = Message.objects.filter(thread=OuterRef("pk"), role__in=["user", "assistant"]).exclude(content="").order_by("-id")
        return qs.annotate(last_text=Subquery(last.values("content")[:1])).order_by("-needs_human", "-updated_at")

    def get_context_data(self, **kwargs):
        from django.db.models import Count, Q

        waiting = services.bot_threads().filter(needs_human=True)
        counts = waiting.aggregate(**{c[0]: Count("pk", filter=Q(external_id__startswith=f"{c[0]}:")) for c in CHANNELS})
        context = super().get_context_data(
            show=self.request.GET.get("show", "waiting"), channel=self.request.GET.get("channel", ""),
            q=self.request.GET.get("q", "").strip(), channels=[(*c, counts[c[0]]) for c in CHANNELS],
            waiting_total=sum(counts.values()), ai_on=services.website_ai_on(),
            show_tabs=[("waiting", "Waiting"), ("live", "With the team"), ("mine", "Mine"), ("all", "All")], **kwargs)
        icons = {c[0]: c for c in CHANNELS}
        for thread in context["page_obj"]:
            thread.channel = icons.get(thread.external_id.split(":", 1)[0], ("", "Chat", "fa-solid fa-comment", "text-muted"))
        return context


class WebsiteChatListView(ChatPageMixin, ListView):
    """Website visitors' conversations, and the website's "AI replies" setting."""
    template_name = "conversations/website_chat_list.html"
    paginate_by = PAGE_SIZE

    def post(self, request, *args, **kwargs):
        from cms.models import SiteSettings

        if not has_role(request.user, ADMIN):
            raise PermissionDenied("Only an Admin can change AI replies for website chat.")
        site = SiteSettings.get_solo()
        site.chat_ai_replies = request.POST.get("chat_ai_replies") == "on"
        site.save(update_fields=["chat_ai_replies", "updated_at"])
        messages.success(request, "AI replies on website chat are ON." if site.chat_ai_replies else
                         "AI replies on website chat are OFF. Visitors' messages wait here for your team.")
        return redirect(f"{reverse('conversations:inbox')}?channel=web")

    def get(self, request, *args, **kwargs):  # the list now lives in the Inbox; this URL keeps the AI-replies switch
        return redirect(f"{reverse('conversations:inbox')}?channel=web&show={request.GET.get('show', 'waiting')}")

    def get_queryset(self):
        show, qs = self.request.GET.get("show", "waiting"), services.website_threads().select_related("handled_by")
        if show == "waiting":
            qs = qs.filter(needs_human=True)
        elif show == "mine":
            qs = qs.filter(human_mode=True, handled_by=self.request.user)
        elif show == "live":
            qs = qs.filter(human_mode=True)
        return qs.order_by("-needs_human", "-updated_at")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(show=self.request.GET.get("show", "waiting"),
                                           ai_on=services.website_ai_on(), **kwargs)
        for thread in context["page_obj"]:  # one page (25 rows): a query each is fine
            thread.last = thread.messages.filter(role__in=["user", "assistant"]).exclude(content="").order_by("-id").first()
        return context


class WebsiteChatView(ChatPageMixin, ActionsMixin, DetailView):
    """One website chat: read it live (the page polls ?format=json&after=<id>), take it over, reply, hand back."""
    template_name = "conversations/website_chat.html"
    pk_url_kwarg = "thread_id"
    context_object_name = "thread"

    def get_queryset(self):
        return services.website_threads().select_related("handled_by")

    def get(self, request, *args, **kwargs):
        if request.GET.get("format") != "json":
            return super().get(request, *args, **kwargs)
        thread, after = self.get_object(), int_or(request.GET.get("after"), 0)
        rows = [dict(m, at=m["at"].isoformat()) for m in services.transcript(thread) if m["id"] > after]
        return JsonResponse({"messages": rows, "human": thread.human_mode, "waiting": thread.needs_human})

    def get_context_data(self, **kwargs):
        from crm.models import Opportunity

        thread, ai_on = self.object, services.website_ai_on()
        opportunity = Opportunity.objects.select_related("customer").filter(thread=thread).first()
        return super().get_context_data(
            chat_state=services.state(thread, ai_on), ai_on=ai_on, settings_url=reverse("conversations:website-chat"),
            customer=opportunity.customer if opportunity else None, opportunity=opportunity,
            transcript=services.transcript(thread), reply_form=ReplyForm(), **kwargs)

    def done(self):
        if self.request.headers.get("Accept") == "application/json":
            return JsonResponse({"ok": True})
        return redirect("conversations:website-chat-thread", self.object.pk)

    def post_take(self):
        chat.take_over(self.object, self.request.user)
        return self.done()

    def post_release(self):
        chat.hand_back(self.object)
        messages.success(self.request, "The AI answers this chat again." if services.website_ai_on()
                         else "Handed back, but AI replies are off for website chat.")
        return self.done()

    def post_reply(self):
        """Pushed live to the visitor's chat widget; replying takes the chat over."""
        form = ReplyForm(self.request.POST)
        if not form.is_valid():
            messages.error(self.request, "Write a reply (up to 2000 characters).")
            return self.done()
        chat.post_staff_reply(self.object, self.request.user, form.cleaned_data["content"])
        return self.done()


def open_chat(request, thread_id):
    """The one link for "open this conversation" (notifications, CRM, AI threads): website chats open in
    AI → Website Chat, WhatsApp / Instagram / Messenger chats on their Meta chat page."""
    if not request.user.is_authenticated:
        return redirect(f"{reverse('dashboard-login')}?next={request.path}")
    if not has_role(request.user, VIEWER):
        raise PermissionDenied
    thread = get_object_or_404(services.bot_threads(), pk=thread_id)
    if services.is_website(thread):
        return redirect("conversations:website-chat-thread", thread.pk)
    from crm.services import contact_for_thread

    if contact := contact_for_thread(thread):
        return redirect("dashboard-contact", contact.pk)
    raise Http404("This chat's contact no longer exists.")
