"""Creative Studio: an idea becomes a script (LLM), then a short video (Remotion + voice), an image or a PDF."""

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver


class CreativeAsset(models.Model):
    class Kind(models.TextChoices):
        VIDEO = "video", "Short video"
        PRODUCT = "product", "SaaS product video"
        IMAGE = "image", "Image"
        PDF = "pdf", "PDF"

    class Format(models.TextChoices):
        STORY = "story", "Vertical 9:16 (Reels, Shorts, Stories)"
        PORTRAIT = "portrait", "Portrait 4:5 (posters, carousels)"
        SQUARE = "square", "Square 1:1 (feed post)"
        LANDSCAPE = "landscape", "Landscape 16:9 (YouTube, LinkedIn)"
        A4 = "a4", "A4 document"

    class DocType(models.TextChoices):
        ONE_PAGER = "one_pager", "One-pager / brochure"
        PROPOSAL = "proposal", "Project proposal"
        BRD = "brd", "BRD (business requirements)"
        FRS = "frs", "FRS (functional requirements)"
        REQUIREMENTS = "requirements", "Project requirements / SRS"
        RESEARCH = "research", "Research paper / report"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SCRIPTING = "scripting", "Writing script"
        DRAFT = "draft", "Script ready"
        RENDERING = "rendering", "Rendering"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    class Review(models.TextChoices):
        NONE = "", "Not in review"
        PENDING = "pending", "Review pending"
        APPROVED = "approved", "Approved"
        REWORK = "rework", "Rework requested"

    SIZES = {Format.STORY: (1080, 1920), Format.PORTRAIT: (1080, 1350), Format.SQUARE: (1080, 1080), Format.LANDSCAPE: (1920, 1080)}

    kind = models.CharField(max_length=10, choices=Kind.choices, db_index=True)
    format = models.CharField(max_length=12, choices=Format.choices, default=Format.STORY)
    title = models.CharField(max_length=200)
    brief = models.TextField(max_length=4000, help_text="What it is about, who it is for, the tone, the call to action")
    voice = models.CharField(max_length=64, blank=True, help_text="Video voiceover. Blank: picked from the script's language")
    doc_type = models.CharField(max_length=16, choices=DocType.choices, default=DocType.ONE_PAGER, help_text="PDFs only")
    script = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED, db_index=True)
    queued_for = models.CharField(max_length=8, blank=True, help_text="script | render: the job waiting in the worker queue")
    output = models.FileField(upload_to="creative_studio/%Y/%m/", blank=True)
    duration = models.FloatField(null=True, blank=True, help_text="Seconds, for videos")
    error = models.TextField(blank=True)
    autopilot = models.BooleanField(default=False, help_text="Made from an approved idea: script and render run by themselves")
    review = models.CharField(max_length=10, choices=Review.choices, blank=True, default="", db_index=True)
    feedback = models.TextField(blank=True, max_length=2000, help_text="What to change on the next rework")
    music = models.CharField(max_length=20, blank=True, default="auto",
                             help_text='Videos: "auto" (default track, else built-in), "none", "builtin", or a MusicTrack id')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="creative_assets")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return self.title

    @property
    def size(self) -> tuple[int, int]:
        return self.SIZES.get(self.format, (1080, 1920))

    @property
    def is_video(self) -> bool:
        return self.kind in (self.Kind.VIDEO, self.Kind.PRODUCT)

    @property
    def slide_count(self) -> int:
        return len((self.script or {}).get("slides") or []) or (1 if self.kind == self.Kind.IMAGE else 0)

    @property
    def type_label(self) -> str:
        """What it is, in words a reviewer understands at a glance."""
        if self.kind == self.Kind.IMAGE:
            return "Poster carousel" if self.slide_count > 1 else "Poster"
        if self.kind == self.Kind.PDF:
            return "PDF · " + self.get_doc_type_display().split(" (")[0]
        return self.get_kind_display()

    @property
    def duration_label(self) -> str:
        return f"{int(self.duration // 60)}:{int(self.duration % 60):02d}" if self.duration else ""

    @property
    def busy(self) -> bool:
        return self.status in (self.Status.QUEUED, self.Status.SCRIPTING, self.Status.RENDERING)

    @property
    def stage(self) -> str:
        """Where it is in the pipeline: script | render | review | done | edit | failed."""
        if self.status == self.Status.FAILED:
            return "failed"
        if self.status == self.Status.SCRIPTING or (self.status == self.Status.QUEUED and self.queued_for == "script"):
            return "script"
        if self.status in (self.Status.QUEUED, self.Status.RENDERING):
            return "render"
        if self.review == self.Review.PENDING:
            return "review"
        return "done" if self.status == self.Status.DONE else "edit"


class ContentIdea(models.Model):
    """A topic found by research (news, YouTube, your own data). Approving it queues a CreativeAsset."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    class Origin(models.TextChoices):
        DAILY = "daily", "Daily research"
        MANUAL = "manual", "Find ideas button"

    title = models.CharField(max_length=200)
    angle = models.TextField(max_length=2000, help_text="The hook and what the piece should say; becomes the brief")
    why = models.TextField(blank=True, max_length=1000, help_text="Why now: the trend or question behind it")
    kind = models.CharField(max_length=10, choices=CreativeAsset.Kind.choices, default=CreativeAsset.Kind.VIDEO)
    format = models.CharField(max_length=12, choices=CreativeAsset.Format.choices, default=CreativeAsset.Format.STORY)
    sources = models.JSONField(default=list, blank=True, help_text='[{"type": "news|youtube", "title", "url", "detail"}]')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    origin = models.CharField(max_length=10, choices=Origin.choices, default=Origin.DAILY)
    asset = models.OneToOneField(CreativeAsset, on_delete=models.SET_NULL, null=True, blank=True, related_name="idea")
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return self.title


class AssetImage(models.Model):
    """A picture the user attached for one slot of an asset: a feature screenshot, the logo, a photo."""

    asset = models.ForeignKey(CreativeAsset, on_delete=models.CASCADE, related_name="images")
    slot = models.CharField(max_length=40, help_text='e.g. "logo", "photo", "scene-2", "section-1"')
    file = models.FileField(upload_to="creative_studio/uploads/%Y/%m/")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["asset", "slot"], name="creative_studio_one_image_per_slot")]

    def __str__(self) -> str:
        return f"{self.asset} · {self.slot}"


class MusicTrack(models.Model):
    """Background music for videos. Use tracks you have the right to use (e.g. YouTube Audio Library, Pixabay Music)."""

    title = models.CharField(max_length=120)
    file = models.FileField(upload_to="creative_studio/music/")
    is_default = models.BooleanField(default=False, help_text="Used by videos set to Auto")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-is_default", "title")

    def __str__(self) -> str:
        return self.title

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:  # one default
            MusicTrack.objects.filter(is_default=True).exclude(pk=self.pk).update(is_default=False)


class StudioVoice(models.Model):
    """A voice Chatterbox speaks in, cloned from a 10-30 s recording: your own, or one you have permission to use."""

    name = models.CharField(max_length=80)
    sample = models.FileField(upload_to="creative_studio/voices/", help_text="24 kHz mono WAV, at most 30 s")
    is_default = models.BooleanField(default=False, help_text="Speaks every video whose voice is Auto")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-is_default", "name")

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:  # one default
            StudioVoice.objects.filter(is_default=True).exclude(pk=self.pk).update(is_default=False)


class StudioSkill(models.Model):
    """Your edited copy of a skill (creative_studio/skills/<kind>.md). Deleting it brings the built-in one back."""

    kind = models.CharField(max_length=10, unique=True, choices=CreativeAsset.Kind.choices)
    content = models.TextField(max_length=20000)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.get_kind_display()


@receiver(post_delete, sender=CreativeAsset)
@receiver(post_delete, sender=AssetImage)
@receiver(post_delete, sender=MusicTrack)
@receiver(post_delete, sender=StudioVoice)
def _remove_file(sender, instance, **kwargs):
    # A signal, not delete(): bulk/admin deletes skip Model.delete() and would leave files behind.
    field = instance.output if sender is CreativeAsset else instance.sample if sender is StudioVoice else instance.file
    field.delete(save=False)
