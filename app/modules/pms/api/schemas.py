"""Pydantic v2 DTOs for PMS."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# Bounds mirror the Numeric(12,2) / Numeric(8,2) columns so bad input is a 422, not a DB error.
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Hours = Annotated[Decimal, Field(ge=0, max_digits=8, decimal_places=2)]


ProjectHealth = Literal["on_track", "at_risk", "delayed", "completed"]


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    health: ProjectHealth = "on_track"
    customer_id: int | None = None
    opportunity_id: int | None = None
    budget: Money = Decimal("0.00")
    start_date: date | None = None
    due_date: date | None = None


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: str
    status: str
    health: str
    owner_id: int | None
    customer_id: int | None
    opportunity_id: int | None
    budget: Decimal
    start_date: date | None
    due_date: date | None
    created_at: datetime


class MilestoneCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    due_date: date | None = None


class MilestoneRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: int
    title: str
    due_date: date | None
    done: bool


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=240)
    description: str = ""
    parent_id: int | None = None
    milestone_id: int | None = None
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    due_date: date | None = None
    expected_hours: Hours = Decimal("0.00")


class TaskTreeNodeSchema(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str = ""
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    expected_hours: Hours = Decimal("0.00")
    children: list["TaskTreeNodeSchema"] = Field(default_factory=list)


class TaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: Literal["open", "working", "review", "done", "cancelled"] | None = None
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    parent_id: int | None = None


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: int
    parent_id: int | None
    milestone_id: int | None
    is_group: bool
    title: str
    description: str
    status: str
    priority: str
    expected_hours: Decimal
    actual_hours: Decimal
    started_at: datetime | None
    completed_at: datetime | None


class TimeLogCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    hours: Decimal = Field(ge=Decimal("0.05"), le=24, decimal_places=2)  # Django log_time bounds
    note: str = ""
    logged_date: date


class TimeLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    task_id: int
    user_id: int | None
    hours: Decimal
    note: str
    logged_date: date
