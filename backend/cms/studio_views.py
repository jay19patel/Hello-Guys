"""Custom CMS Studio views replacing Django Admin for all CMS models."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.text import slugify
from django.views import View
from django.views.generic import CreateView, ListView, TemplateView, UpdateView

from core.roles import ADMIN, AGENT, VIEWER, RoleRequiredMixin, has_role
from core.safety import int_or, redirect_next

from cms.forms import (
    AboutBlockForm,
    AboutProfileForm,
    AboutStatForm,
    BlogPostForm,
    FAQForm,
    ProjectForm,
    ProjectSectionForm,
    SiteSettingsForm,
    SolutionForm,
    TechSkillForm,
    TestimonialForm,
    WorkflowStepForm,
    YouTubeVideoForm,
)
from cms.models import (
    AboutBlock,
    AboutProfile,
    AboutStat,
    BlogComment,
    BlogPost,
    FAQ,
    Project,
    ProjectSection,
    SiteSettings,
    Solution,
    TechSkill,
    Testimonial,
    WorkflowStep,
    YouTubeVideo,
)
PAGE_SIZE = 25


def _unique_slug(model_cls, title: str, *, fallback: str = "item", max_len: int = 200) -> str:
    base = (slugify(title) or fallback)[:max_len]
    slug, n = base, 2
    while model_cls.objects.filter(slug=slug).exists():
        suffix = f"-{n}"
        slug = f"{base[: max_len - len(suffix)]}{suffix}"
        n += 1
    return slug


class CMSView(RoleRequiredMixin):
    """Base mixin for CMS Studio pages: Viewer can read, Agent+ can edit."""

    role = VIEWER
    edit_role = AGENT


class CMSOverviewView(CMSView, TemplateView):
    """CMS Studio dashboard with counts across all content modules."""

    template_name = "cms/overview.html"

    def get_context_data(self, **kwargs):
        site = SiteSettings.get_solo()
        return super().get_context_data(
            site=site,
            counts={
                "blog_posts": BlogPost.objects.count(),
                "blog_published": BlogPost.objects.filter(is_published=True).count(),
                "comments_pending": BlogComment.objects.filter(is_approved=False).count(),
                "comments_total": BlogComment.objects.count(),
                "projects": Project.objects.count(),
                "projects_featured": Project.objects.filter(featured=True).count(),
                "solutions": Solution.objects.count(),
                "skills": TechSkill.objects.count(),
                "testimonials": Testimonial.objects.count(),
                "faqs": FAQ.objects.count(),
                "videos": YouTubeVideo.objects.count(),
                "workflow_steps": WorkflowStep.objects.count(),
                "about_stats": AboutStat.objects.count(),
                "about_blocks": AboutBlock.objects.count(),
            },
            **kwargs,
        )


class CMSSettingsView(CMSView, UpdateView):
    """Edit the singleton SiteSettings record."""

    role = ADMIN
    edit_role = ADMIN
    form_class = SiteSettingsForm
    template_name = "cms/settings.html"

    def get_object(self, queryset=None):
        return SiteSettings.get_solo()

    def get_success_url(self) -> str:
        messages.success(self.request, "Site settings saved.")
        return reverse("cms_studio:settings")


# ---------------------------------------------------------------------------
# Blog Posts & Comments
# ---------------------------------------------------------------------------


class BlogPostListView(CMSView, ListView):
    model = BlogPost
    template_name = "cms/blog_list.html"
    context_object_name = "posts"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        qs = BlogPost.objects.order_by("-published_at", "-created_at")
        q = (self.request.GET.get("q") or "").strip()
        cat = (self.request.GET.get("category") or "").strip()
        pub = (self.request.GET.get("published") or "").strip()
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(slug__icontains=q) | Q(category__icontains=q))
        if cat:
            qs = qs.filter(category=cat)
        if pub == "yes":
            qs = qs.filter(is_published=True)
        elif pub == "no":
            qs = qs.filter(is_published=False)
        return qs

    def get_context_data(self, **kwargs):
        categories = (
            BlogPost.objects.order_by("category").values_list("category", flat=True).distinct()
        )
        return super().get_context_data(
            q=(self.request.GET.get("q") or "").strip(),
            category_filter=(self.request.GET.get("category") or "").strip(),
            published_filter=(self.request.GET.get("published") or "").strip(),
            categories=categories,
            **kwargs,
        )

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        post_obj = get_object_or_404(BlogPost, pk=int_or(request.POST.get("id"), 0))
        action = request.POST.get("action")
        if action == "toggle-publish":
            post_obj.is_published = not post_obj.is_published
            post_obj.save(update_fields=["is_published"])
            state = "published" if post_obj.is_published else "unpublished"
            messages.success(request, f"'{post_obj.title}' {state}.")
        elif action == "delete":
            if not has_role(request.user, ADMIN):
                raise PermissionDenied("Only Admins can delete blog posts.")
            title = post_obj.title
            post_obj.delete()
            messages.success(request, f"Deleted blog post '{title}'.")
        return redirect(request.get_full_path())


class BlogPostCreateView(CMSView, CreateView):
    model = BlogPost
    form_class = BlogPostForm
    template_name = "cms/form.html"

    def form_valid(self, form):
        if not form.instance.slug:
            form.instance.slug = _unique_slug(BlogPost, form.instance.title, fallback="post")
        messages.success(self.request, f"Created '{form.instance.title}'.")
        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse("cms_studio:blog-edit", args=[self.object.pk])

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            title="New Blog Post",
            back=reverse("cms_studio:blog-list"),
            **kwargs,
        )


class BlogPostUpdateView(CMSView, UpdateView):
    model = BlogPost
    form_class = BlogPostForm
    template_name = "cms/blog_form.html"

    def form_valid(self, form):
        messages.success(self.request, f"Updated '{form.instance.title}'.")
        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse("cms_studio:blog-edit", args=[self.object.pk])

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            comments=self.object.comments.order_by("-created_at")[:50],
            **kwargs,
        )


class BlogCommentListView(CMSView, ListView):
    model = BlogComment
    template_name = "cms/comment_list.html"
    context_object_name = "comments"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        qs = BlogComment.objects.select_related("post").order_by("-created_at")
        q = (self.request.GET.get("q") or "").strip()
        approved = (self.request.GET.get("approved") or "").strip()
        if q:
            qs = qs.filter(Q(author_name__icontains=q) | Q(text__icontains=q) | Q(post__title__icontains=q))
        if approved == "yes":
            qs = qs.filter(is_approved=True)
        elif approved == "no":
            qs = qs.filter(is_approved=False)
        return qs

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            q=(self.request.GET.get("q") or "").strip(),
            approved_filter=(self.request.GET.get("approved") or "").strip(),
            **kwargs,
        )

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        comment = get_object_or_404(BlogComment, pk=int_or(request.POST.get("id"), 0))
        action = request.POST.get("action")
        if action == "toggle":
            comment.is_approved = not comment.is_approved
            comment.save(update_fields=["is_approved"])
            messages.success(
                request,
                f"Comment {'approved' if comment.is_approved else 'hidden'}.",
            )
        elif action == "delete":
            if not has_role(request.user, ADMIN):
                raise PermissionDenied("Only Admins can delete comments.")
            comment.delete()
            messages.success(request, "Comment deleted.")
        return redirect_next(request, "cms_studio:comments")


# ---------------------------------------------------------------------------
# Projects & ProjectSections
# ---------------------------------------------------------------------------


class ProjectListView(CMSView, ListView):
    model = Project
    template_name = "cms/project_list.html"
    context_object_name = "projects"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        qs = Project.objects.prefetch_related("sections").order_by("order", "-created_at")
        q = (self.request.GET.get("q") or "").strip()
        cat = (self.request.GET.get("category") or "").strip()
        featured = (self.request.GET.get("featured") or "").strip()
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(subtitle__icontains=q) | Q(description__icontains=q))
        if cat:
            qs = qs.filter(category=cat)
        if featured == "yes":
            qs = qs.filter(featured=True)
        return qs

    def get_context_data(self, **kwargs):
        categories = Project.objects.order_by("category").values_list("category", flat=True).distinct()
        return super().get_context_data(
            q=(self.request.GET.get("q") or "").strip(),
            category_filter=(self.request.GET.get("category") or "").strip(),
            featured_filter=(self.request.GET.get("featured") or "").strip(),
            categories=categories,
            **kwargs,
        )

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        proj = get_object_or_404(Project, pk=int_or(request.POST.get("id"), 0))
        action = request.POST.get("action")
        if action == "toggle-active":
            proj.is_active = not proj.is_active
            proj.save(update_fields=["is_active"])
            messages.success(request, f"'{proj.title}' {'activated' if proj.is_active else 'hidden'}.")
        elif action == "toggle-featured":
            proj.featured = not proj.featured
            proj.save(update_fields=["featured"])
            messages.success(request, f"'{proj.title}' {'featured' if proj.featured else 'unfeatured'}.")
        elif action == "delete":
            if not has_role(request.user, ADMIN):
                raise PermissionDenied("Only Admins can delete projects.")
            title = proj.title
            proj.delete()
            messages.success(request, f"Deleted project '{title}'.")
        return redirect(request.get_full_path())


class ProjectCreateView(CMSView, CreateView):
    model = Project
    form_class = ProjectForm
    template_name = "cms/form.html"

    def form_valid(self, form):
        if not form.instance.slug:
            form.instance.slug = _unique_slug(Project, form.instance.title, fallback="project")
        messages.success(self.request, f"Created project '{form.instance.title}'.")
        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse("cms_studio:project-edit", args=[self.object.pk])

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            title="New Portfolio Project",
            back=reverse("cms_studio:project-list"),
            **kwargs,
        )


class ProjectUpdateView(CMSView, UpdateView):
    model = Project
    form_class = ProjectForm
    template_name = "cms/project_form.html"

    def form_valid(self, form):
        messages.success(self.request, f"Updated project '{form.instance.title}'.")
        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse("cms_studio:project-edit", args=[self.object.pk])

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            sections=self.object.sections.order_by("order", "id"),
            section_form=ProjectSectionForm(),
            **kwargs,
        )


class ProjectSectionActionView(CMSView, View):
    """Add or delete a ProjectSection inline from the project edit page."""

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        project = get_object_or_404(Project, pk=pk)
        action = request.POST.get("action")
        if action == "add-section":
            form = ProjectSectionForm(request.POST)
            if form.is_valid():
                section = form.save(commit=False)
                section.project = project
                section.save()
                messages.success(request, f"Added section '{section.title}'.")
            else:
                messages.error(request, "Could not add section: check required fields.")
        elif action == "delete-section":
            if not has_role(request.user, ADMIN):
                raise PermissionDenied("Only Admins can delete project sections.")
            section = get_object_or_404(ProjectSection, pk=int_or(request.POST.get("section_id"), 0), project=project)
            section.delete()
            messages.success(request, "Section removed.")
        return redirect("cms_studio:project-edit", pk=project.pk)


# ---------------------------------------------------------------------------
# Generic Config-Driven Views for Remaining CMS Models
# ---------------------------------------------------------------------------


CMS_SIMPLE_MODELS = {
    "solutions": {
        "model": Solution,
        "form": SolutionForm,
        "title": "Solutions",
        "singular": "Solution",
        "search_fields": ("title", "tag", "description"),
        "columns": [("num", "#"), ("title", "Title"), ("tag", "Tag"), ("badge", "Badge"), ("order", "Order"), ("is_active", "Active")],
    },
    "skills": {
        "model": TechSkill,
        "form": TechSkillForm,
        "title": "Tech Skills & Tools",
        "singular": "Tech Skill",
        "search_fields": ("name", "category"),
        "columns": [("name", "Name"), ("get_category_display", "Category"), ("proficiency_order", "Order"), ("is_active", "Active")],
    },
    "testimonials": {
        "model": Testimonial,
        "form": TestimonialForm,
        "title": "Testimonials",
        "singular": "Testimonial",
        "search_fields": ("name", "role", "text"),
        "columns": [("name", "Name"), ("role", "Role"), ("rating", "Rating"), ("order", "Order"), ("is_active", "Active")],
    },
    "faqs": {
        "model": FAQ,
        "form": FAQForm,
        "title": "FAQs",
        "singular": "FAQ",
        "search_fields": ("question", "answer", "category"),
        "columns": [("question", "Question"), ("category", "Category"), ("order", "Order"), ("is_active", "Active")],
    },
    "videos": {
        "model": YouTubeVideo,
        "form": YouTubeVideoForm,
        "title": "YouTube Videos",
        "singular": "Video",
        "search_fields": ("title", "video_id", "badge"),
        "columns": [("title", "Title"), ("video_id", "Video ID"), ("badge", "Badge"), ("order", "Order"), ("is_active", "Active")],
    },
    "workflow": {
        "model": WorkflowStep,
        "form": WorkflowStepForm,
        "title": "Workflow Steps",
        "singular": "Workflow Step",
        "search_fields": ("title", "tag", "description"),
        "columns": [("step_num", "Step"), ("title", "Title"), ("tag", "Tag"), ("order", "Order"), ("is_active", "Active")],
    },
    "about-stats": {
        "model": AboutStat,
        "form": AboutStatForm,
        "title": "About Metrics & Stats",
        "singular": "About Stat",
        "search_fields": ("label", "value"),
        "columns": [("value", "Value"), ("suffix", "Suffix"), ("label", "Label"), ("order", "Order"), ("is_active", "Active")],
    },
    "about-blocks": {
        "model": AboutBlock,
        "form": AboutBlockForm,
        "title": "About Custom Blocks",
        "singular": "About Block",
        "search_fields": ("title", "badge", "content"),
        "columns": [("title", "Title"), ("badge", "Badge"), ("col_span", "Span"), ("order", "Order"), ("is_active", "Active")],
    },
}


class CMSModelMixin(CMSView):
    def get_cfg(self) -> dict:
        key = self.kwargs["section"]
        if key not in CMS_SIMPLE_MODELS:
            from django.http import Http404
            raise Http404("Unknown CMS section")
        return CMS_SIMPLE_MODELS[key]


class CMSModelListView(CMSModelMixin, ListView):
    template_name = "cms/generic_list.html"
    context_object_name = "items"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        cfg = self.get_cfg()
        qs = cfg["model"].objects.all()
        q = (self.request.GET.get("q") or "").strip()
        if q:
            cond = Q()
            for field in cfg["search_fields"]:
                cond |= Q(**{f"{field}__icontains": q})
            qs = qs.filter(cond)
        return qs

    def get_context_data(self, **kwargs):
        cfg = self.get_cfg()
        rows = []
        ctx = super().get_context_data(**kwargs)
        for obj in ctx["items"]:
            cells = []
            for attr, _label in cfg["columns"]:
                val = getattr(obj, attr)
                if callable(val):
                    val = val()
                cells.append((attr, val))
            rows.append({"obj": obj, "cells": cells})
        ctx.update({
            "cfg": cfg,
            "section": self.kwargs["section"],
            "rows": rows,
            "q": (self.request.GET.get("q") or "").strip(),
        })
        return ctx

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        cfg = self.get_cfg()
        obj = get_object_or_404(cfg["model"], pk=int_or(request.POST.get("id"), 0))
        action = request.POST.get("action")
        if action == "toggle-active" and hasattr(obj, "is_active"):
            obj.is_active = not obj.is_active
            obj.save(update_fields=["is_active"])
            messages.success(request, f"{cfg['singular']} updated.")
        elif action == "delete":
            if not has_role(request.user, ADMIN):
                raise PermissionDenied("Only Admins can delete CMS records.")
            obj.delete()
            messages.success(request, f"{cfg['singular']} deleted.")
        return redirect(request.get_full_path())


class CMSModelCreateView(CMSModelMixin, CreateView):
    template_name = "cms/form.html"

    def get_form_class(self):
        return self.get_cfg()["form"]

    def form_valid(self, form):
        messages.success(self.request, f"Created {self.get_cfg()['singular']}.")
        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse("cms_studio:section-list", args=[self.kwargs["section"]])

    def get_context_data(self, **kwargs):
        cfg = self.get_cfg()
        return super().get_context_data(
            title=f"New {cfg['singular']}",
            back=reverse("cms_studio:section-list", args=[self.kwargs["section"]]),
            **kwargs,
        )


class CMSModelUpdateView(CMSModelMixin, UpdateView):
    template_name = "cms/form.html"

    def get_queryset(self):
        return self.get_cfg()["model"].objects.all()

    def get_form_class(self):
        return self.get_cfg()["form"]

    def form_valid(self, form):
        messages.success(self.request, f"Updated {self.get_cfg()['singular']}.")
        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse("cms_studio:section-list", args=[self.kwargs["section"]])

    def get_context_data(self, **kwargs):
        cfg = self.get_cfg()
        return super().get_context_data(
            title=f"Edit {cfg['singular']}",
            back=reverse("cms_studio:section-list", args=[self.kwargs["section"]]),
            **kwargs,
        )


class CMSAboutProfileView(CMSView, UpdateView):
    """Edit the singleton AboutProfile record."""

    role = ADMIN
    edit_role = ADMIN
    form_class = AboutProfileForm
    template_name = "cms/about.html"

    def get_object(self, queryset=None):
        return AboutProfile.get_solo()

    def get_success_url(self) -> str:
        messages.success(self.request, "About profile saved.")
        return reverse("cms_studio:about")
