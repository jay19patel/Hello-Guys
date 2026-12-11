"""Pydantic v2 DTOs for CMS Public & Studio APIs."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class SiteSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    brand_name: str | None = None
    tagline: str | None = None
    contact_email: str | None = None
    phone_no_placeholder: str | None = None
    chat_ai_replies: bool | None = None
    maintenance_mode: bool | None = None
    maintenance_message: str | None = None
    api_solutions_enabled: bool | None = None
    api_projects_enabled: bool | None = None
    api_blog_enabled: bool | None = None
    api_faqs_enabled: bool | None = None
    api_skills_enabled: bool | None = None
    api_testimonials_enabled: bool | None = None
    api_videos_enabled: bool | None = None
    api_workflow_enabled: bool | None = None
    api_about_enabled: bool | None = None


class SiteSettingsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    brand_name: str
    tagline: str
    contact_email: str
    phone_no_placeholder: str
    chat_ai_replies: bool
    maintenance_mode: bool
    maintenance_message: str
    api_solutions_enabled: bool
    api_projects_enabled: bool
    api_blog_enabled: bool
    api_faqs_enabled: bool
    api_skills_enabled: bool
    api_testimonials_enabled: bool
    api_videos_enabled: bool
    api_workflow_enabled: bool
    api_about_enabled: bool


class SolutionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=180)
    slug: str = ""
    summary: str = ""
    description: str = ""
    tech_stack: list[str] = Field(default_factory=list)


class SolutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    slug: str
    summary: str
    description: str
    tech_stack_json: list[str]
    is_active: bool


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=180)
    slug: str = ""
    summary: str = ""
    client_name: str = ""
    challenge: str = ""
    solution_text: str = ""
    results: str = ""
    technologies: list[str] = Field(default_factory=list)
    featured: bool = False


class ProjectSectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    section_type: str
    content: str


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    slug: str
    summary: str
    client_name: str
    challenge: str
    solution_text: str
    results: str
    technologies_json: list[str]
    featured: bool
    sections: list[ProjectSectionRead] = Field(default_factory=list)


class FAQCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1)
    order: int = 0


class FAQRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    question: str
    answer: str
    order: int


class BlogPostCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=220)
    slug: str = ""
    excerpt: str = ""
    content: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    is_published: bool = True


class BlogPostRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    slug: str
    excerpt: str
    content: str
    tags_json: list[str]
    views_count: int
    likes_count: int
    is_published: bool
    created_at: datetime


class BlogCommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    author_name: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=2000)


class BlogCommentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    author_name: str
    body: str
    created_at: datetime


class AboutUpdateRequest(BaseModel):
    headline: str = ""
    bio: str = ""
    mission: str = ""


class SyncResultRead(BaseModel):
    documents_synced: int


class HomeOverviewRead(BaseModel):
    brand_name: str
    tagline: str
    chat_ai_replies: bool
    solutions: list[SolutionRead]
    projects: list[ProjectRead]
    faqs: list[FAQRead]
    recent_posts: list[BlogPostRead]


class EngagementRead(BaseModel):
    likes_count: int
    views_count: int
    comments: list[BlogCommentRead]


class TechSkillRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    category: str
    proficiency: int


class TestimonialRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    client_name: str
    company: str
    quote: str
    rating: int


class YouTubeVideoRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    video_id: str
    description: str


class WorkflowStepRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    step_number: int
    title: str
    description: str


class AboutProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    headline: str
    bio: str
    mission: str


class AboutStatRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    label: str
    value: str


class AboutBlockRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    title: str
    body: str


class AboutBundleRead(BaseModel):
    profile: AboutProfileRead
    stats: list[AboutStatRead]
    blocks: list[AboutBlockRead]
