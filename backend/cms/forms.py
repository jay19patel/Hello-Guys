"""Forms for the custom CMS Studio UI."""

from django import forms

from cms.models import (
    AboutBlock,
    AboutProfile,
    AboutStat,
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


class SiteSettingsForm(forms.ModelForm):
    """Global website settings form."""

    class Meta:
        model = SiteSettings
        exclude = ("created_at", "updated_at")
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 3}),
            "meta_description": forms.Textarea(attrs={"rows": 2}),
            "maintenance_message": forms.Textarea(attrs={"rows": 3}),
        }


class BlogPostForm(forms.ModelForm):
    """Blog post create/edit form."""

    class Meta:
        model = BlogPost
        fields = (
            "title",
            "slug",
            "category",
            "is_published",
            "published_at",
            "cover_image",
            "content",
            "link",
            "link_text",
        )
        widgets = {
            "content": forms.Textarea(attrs={"rows": 12}),
            "published_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False
        self.fields["published_at"].input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"]


class ProjectForm(forms.ModelForm):
    """Portfolio project / case study form."""

    class Meta:
        model = Project
        fields = (
            "title",
            "slug",
            "subtitle",
            "category",
            "status",
            "client",
            "description",
            "image",
            "live_url",
            "github_url",
            "technologies",
            "overview",
            "challenge",
            "solution",
            "start_date",
            "end_date",
            "featured",
            "order",
            "is_active",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "overview": forms.Textarea(attrs={"rows": 4}),
            "challenge": forms.Textarea(attrs={"rows": 4}),
            "solution": forms.Textarea(attrs={"rows": 4}),
            "technologies": forms.Textarea(attrs={"rows": 2}),
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False
        if "technologies" in self.fields:
            self.fields["technologies"].required = False

    def clean_technologies(self):
        val = self.cleaned_data.get("technologies")
        if not val:
            return []
        if isinstance(val, list):
            return val
        if isinstance(val, str):
            import json
            try:
                parsed = json.loads(val)
                if isinstance(parsed, list):
                    return parsed
            except Exception:
                pass
            return [x.strip() for x in val.split(",") if x.strip()]
        return []


class ProjectSectionForm(forms.ModelForm):
    """Inline case study section form."""

    class Meta:
        model = ProjectSection
        fields = ("title", "section_type", "content", "headers", "rows", "order")
        widgets = {
            "content": forms.Textarea(attrs={"rows": 3}),
            "headers": forms.Textarea(attrs={"rows": 2}),
            "rows": forms.Textarea(attrs={"rows": 2}),
        }


def _parse_str_list(val) -> list:
    if not val:
        return []
    if isinstance(val, list):
        return val
    if isinstance(val, str):
        import json

        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass
        return [x.strip() for x in val.split(",") if x.strip()]
    return []


class SolutionForm(forms.ModelForm):
    class Meta:
        model = Solution
        fields = (
            "num",
            "tag",
            "title",
            "slug",
            "description",
            "icon",
            "image",
            "badge",
            "action_text",
            "tech_stack",
            "is_light",
            "order",
            "is_active",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "tech_stack": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["slug"].required = False
        if "tech_stack" in self.fields:
            self.fields["tech_stack"].required = False

    def clean_tech_stack(self):
        return _parse_str_list(self.cleaned_data.get("tech_stack"))


class TechSkillForm(forms.ModelForm):
    class Meta:
        model = TechSkill
        fields = ("name", "category", "icon_url", "proficiency_order", "is_active")


class TestimonialForm(forms.ModelForm):
    class Meta:
        model = Testimonial
        fields = ("name", "role", "rating", "avatar", "text", "order", "is_active")
        widgets = {"text": forms.Textarea(attrs={"rows": 4})}


class FAQForm(forms.ModelForm):
    class Meta:
        model = FAQ
        fields = ("question", "category", "answer", "order", "is_active")
        widgets = {"answer": forms.Textarea(attrs={"rows": 4})}


class YouTubeVideoForm(forms.ModelForm):
    class Meta:
        model = YouTubeVideo
        fields = ("video_id", "title", "badge", "description", "order", "is_active")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class WorkflowStepForm(forms.ModelForm):
    class Meta:
        model = WorkflowStep
        fields = ("step_num", "title", "tag", "icon", "phase_milestone", "description", "order", "is_active")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class AboutProfileForm(forms.ModelForm):
    class Meta:
        model = AboutProfile
        exclude = ("created_at", "updated_at")
        widgets = {
            "hero_subtitle": forms.Textarea(attrs={"rows": 2}),
            "intro_text": forms.Textarea(attrs={"rows": 3}),
            "founder_bio": forms.Textarea(attrs={"rows": 4}),
            "mission_text": forms.Textarea(attrs={"rows": 3}),
            "vision_text": forms.Textarea(attrs={"rows": 3}),
        }


class AboutStatForm(forms.ModelForm):
    class Meta:
        model = AboutStat
        fields = ("value", "suffix", "label", "is_counter", "is_dark", "order", "is_active")


class AboutBlockForm(forms.ModelForm):
    class Meta:
        model = AboutBlock
        fields = ("badge", "title", "icon", "col_span", "content", "is_dark", "order", "is_active")
        widgets = {"content": forms.Textarea(attrs={"rows": 4})}
