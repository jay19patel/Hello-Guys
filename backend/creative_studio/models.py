"""Creative Studio: an idea becomes a script (LLM), then a content pack (long video + short + carousel from one script),
a short video, a SaaS product video or a poster carousel."""

from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone


class CreativeAsset(models.Model):
    class Kind(models.TextChoices):
        PACK = "pack", "Content pack"
        VIDEO = "video", "Short video"
        PRODUCT = "product", "SaaS product video"
        IMAGE = "image", "Image"

    class Format(models.TextChoices):
        STORY = "story", "Vertical 9:16 (Reels, Shorts, Stories)"
        PORTRAIT = "portrait", "Portrait 4:5 (posters, carousels)"
        SQUARE = "square", "Square 1:1 (feed post)"
        LANDSCAPE = "landscape", "Landscape 16:9 (YouTube, LinkedIn)"

    class Theme(models.TextChoices):
        LIGHT = "light", "Light: airy gradient, white cards, serif accents"
        DARK = "dark", "Dark: black tech explainer, blue accents"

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

    class Renderer(models.TextChoices):
        BOTH = "both", "HyperFrames + Remotion (Best)"
        HYPERFRAMES = "hyperframes", "HyperFrames (HTML + GSAP)"
        REMOTION = "remotion", "Remotion (React Kinetic)"

    SIZES = {Format.STORY: (1080, 1920), Format.PORTRAIT: (1080, 1350), Format.SQUARE: (1080, 1080), Format.LANDSCAPE: (1920, 1080)}

    kind = models.CharField(max_length=10, choices=Kind.choices, db_index=True)
    format = models.CharField(max_length=12, choices=Format.choices, default=Format.STORY)
    title = models.CharField(max_length=200)
    brief = models.TextField(max_length=4000, help_text="What it is about, who it is for, the tone, the call to action")
    voice = models.CharField(max_length=64, blank=True, help_text="Video voiceover. Blank: picked from the script's language")
    renderer = models.CharField(max_length=16, choices=Renderer.choices, default=Renderer.BOTH,
                                help_text="Videos: render with HyperFrames + Remotion together, HyperFrames only, or Remotion only")
    # Content packs: one script, up to three outputs. `output` holds the long video; each part can be switched off.
    make_long = models.BooleanField(default=True, help_text="Packs: make the long video (16:9)")
    make_short = models.BooleanField(default=True, help_text="Packs: make the short (9:16)")
    make_images = models.BooleanField(default=True, help_text="Packs: make the carousel images (4:5)")
    theme = models.CharField(max_length=8, choices=Theme.choices, default=Theme.LIGHT, help_text="Packs: the look")
    short_output = models.FileField(upload_to="creative_studio/%Y/%m/", blank=True)
    images_output = models.FileField(upload_to="creative_studio/%Y/%m/", blank=True, help_text="ZIP of the carousel PNGs")
    script = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT, db_index=True)  # "queued" only once a job is sent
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
    def is_pack(self) -> bool:
        return self.kind == self.Kind.PACK

    @property
    def slide_count(self) -> int:
        if self.is_pack:
            return int((self.script or {}).get("slides_made") or 0)
        return len((self.script or {}).get("slides") or []) or (1 if self.kind == self.Kind.IMAGE else 0)

    @property
    def parts(self) -> list[str]:
        """The pack outputs switched on, in order: long, short, images."""
        return [p for p, on in (("long", self.make_long), ("short", self.make_short), ("images", self.make_images)) if on]

    @property
    def preview_video(self):
        """The file the gallery card takes a frame from: the video itself, or a pack's long video, else its short."""
        if self.is_pack:
            return self.output or self.short_output or None
        return self.output if self.is_video else None

    @property
    def has_output(self) -> bool:
        return bool(self.output or self.short_output or self.images_output)

    @property
    def type_label(self) -> str:
        """What it is, in words a reviewer understands at a glance."""
        if self.kind == self.Kind.IMAGE:
            return "Poster carousel" if self.slide_count > 1 else "Poster"
        if self.is_pack:
            return "Content pack"
        return self.get_kind_display()

    @property
    def duration_label(self) -> str:
        return f"{int(self.duration // 60)}:{int(self.duration % 60):02d}" if self.duration else ""

    @property
    def busy(self) -> bool:
        return self.status in (self.Status.QUEUED, self.Status.SCRIPTING, self.Status.RENDERING)

    # A job older than this is not running any more: the worker restarted or died (actor time limits: 5 / 60 minutes).
    STUCK_AFTER = {"queued": timedelta(minutes=10), "scripting": timedelta(minutes=7), "rendering": timedelta(minutes=65)}

    @property
    def stuck(self) -> bool:
        """Busy on paper, but no worker will finish it: never sent to the queue, or older than its time limit. A queued
        job only counts as stuck when nothing else is being made (a long queue is not a stuck one)."""
        if not self.busy:
            return False
        if self.status == self.Status.QUEUED and not self.queued_for:
            return True
        if timezone.now() - self.updated_at < self.STUCK_AFTER[self.status]:
            return False
        if self.status == self.Status.QUEUED:
            return not CreativeAsset.objects.filter(status__in=[self.Status.SCRIPTING, self.Status.RENDERING]).exists()
        return True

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
    if sender is CreativeAsset:
        for field in (instance.output, instance.short_output, instance.images_output):
            field.delete(save=False)
        return
    (instance.sample if sender is StudioVoice else instance.file).delete(save=False)
