"""SQLAlchemy 2.0 ORM models for CMS."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.shared.mixins import SingletonMixin, TimestampMixin, utc_now


class SiteSettings(SingletonMixin, TimestampMixin, Base):
    """Singleton website configuration, maintenance toggle, and granular API switches."""

    __tablename__ = "cms_site_settings"

    brand_name: Mapped[str] = mapped_column(String(120), default="Hello-Guys", nullable=False)
    tagline: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    contact_email: Mapped[str] = mapped_column(String(254), default="", nullable=False)
    phone_no_placeholder: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    social_links_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    chat_ai_replies: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    maintenance_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    maintenance_message: Mapped[str] = mapped_column(Text, default="", nullable=False)

    api_solutions_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    api_projects_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    api_skills_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    api_testimonials_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    api_faqs_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    api_videos_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    api_blog_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    api_workflow_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    api_about_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AboutProfile(SingletonMixin, TimestampMixin, Base):
    __tablename__ = "cms_about_profiles"

    headline: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    bio: Mapped[str] = mapped_column(Text, default="", nullable=False)
    mission: Mapped[str] = mapped_column(Text, default="", nullable=False)


class AboutStat(TimestampMixin, Base):
    __tablename__ = "cms_about_stats"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    value: Mapped[str] = mapped_column(String(80), nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class AboutBlock(TimestampMixin, Base):
    __tablename__ = "cms_about_blocks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Solution(TimestampMixin, Base):
    __tablename__ = "cms_solutions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    slug: Mapped[str] = mapped_column(String(180), unique=True, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tech_stack_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Project(TimestampMixin, Base):
    __tablename__ = "cms_projects"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    slug: Mapped[str] = mapped_column(String(180), unique=True, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    client_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    challenge: Mapped[str] = mapped_column(Text, default="", nullable=False)
    solution_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    results: Mapped[str] = mapped_column(Text, default="", nullable=False)
    technologies_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    sections: Mapped[list["ProjectSection"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", lazy="raise"
    )


class ProjectSection(TimestampMixin, Base):
    __tablename__ = "cms_project_sections"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("cms_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    section_type: Mapped[str] = mapped_column(String(24), default="text", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    headers_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    rows_json: Mapped[list[list[Any]]] = mapped_column(JSON, default=list, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    project: Mapped[Project] = relationship(back_populates="sections", lazy="raise")


class TechSkill(TimestampMixin, Base):
    __tablename__ = "cms_tech_skills"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(40), default="backend", nullable=False)
    proficiency: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Testimonial(TimestampMixin, Base):
    __tablename__ = "cms_testimonials"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    client_name: Mapped[str] = mapped_column(String(140), nullable=False)
    company: Mapped[str] = mapped_column(String(140), default="", nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class FAQ(TimestampMixin, Base):
    __tablename__ = "cms_faqs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    question: Mapped[str] = mapped_column(String(300), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class YouTubeVideo(TimestampMixin, Base):
    __tablename__ = "cms_youtube_videos"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    video_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class WorkflowStep(TimestampMixin, Base):
    __tablename__ = "cms_workflow_steps"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    step_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class BlogPost(TimestampMixin, Base):
    __tablename__ = "cms_blog_posts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(220), nullable=False)
    slug: Mapped[str] = mapped_column(String(220), unique=True, nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tags_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    views_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    likes_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BlogComment(Base):
    __tablename__ = "cms_blog_comments"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    post_id: Mapped[int] = mapped_column(
        ForeignKey("cms_blog_posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_name: Mapped[str] = mapped_column(String(120), nullable=False)
    author_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_approved: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class BlogLike(Base):
    __tablename__ = "cms_blog_likes"
    __table_args__ = (UniqueConstraint("post_id", "author_hash", name="uq_cms_blog_like_visitor"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    post_id: Mapped[int] = mapped_column(
        ForeignKey("cms_blog_posts.id", ondelete="CASCADE"), nullable=False
    )
    author_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
