"""Request bodies and shared parameter types for the HTTP API."""
from typing import Literal

from pydantic import BaseModel, Field

Mode = Literal["all", "live", "demo", "historical", "replay"]
Severity = Literal["low", "medium", "high", "critical"]
Status = Literal["open", "investigating", "resolved"]


class SourceInput(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    label: str = Field(default="", max_length=100)


class SourceStatus(BaseModel):
    active: bool


class DemoInput(BaseModel):
    action: Literal["start", "stop", "reset", "trigger"]
    scenario: str = Field(default="", max_length=32)


class ReplayInput(BaseModel):
    source_id: int = Field(gt=0)
    speed: int = Field(ge=1, le=100)


class AssistantInput(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    incident_id: int | None = Field(default=None, gt=0)
    mode: Mode = "all"


class IncidentStatus(BaseModel):
    status: Status
