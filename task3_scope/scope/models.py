"""Typed hand-offs between agents. Every LLM output is validated against one of these."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Quote(BaseModel):
    meeting: str
    speaker: str
    text: str  # must appear verbatim in the transcript; checked in code, not trusted


class RawRequirement(BaseModel):
    """What the extractor sees in ONE chunk of ONE meeting."""
    title: str
    detail: str
    stance: Literal["wants", "drops"] = "wants"
    priority: Literal["must", "should", "nice"] = "should"
    quote: str = ""
    speaker: str = ""


class Requirement(BaseModel):
    id: str
    title: str
    detail: str
    priority: Literal["must", "should", "nice"] = "should"
    evidence: list[Quote] = []
    verified: bool = True            # False = no quote could be found in the transcript
    meeting: str = ""                # meeting where it was first asked for


class FitResult(BaseModel):
    req_id: str
    fit: Literal["existing_feature", "partial", "custom_work", "unknown"]
    explanation: str = ""
    sources: list[str] = []


class Question(BaseModel):
    req_id: str | None = None
    question: str
    why: str = ""


class Task(BaseModel):
    req_id: str
    title: str
    hours_low: float = Field(ge=0)
    hours_likely: float = Field(ge=0)
    hours_high: float = Field(ge=0)
    kind: Literal["configuration", "custom_dev", "design", "qa", "pm"] = "custom_dev"
    assumptions: list[str] = []


class ScopeItem(BaseModel):
    req: Requirement
    fit: FitResult | None = None
    tasks: list[Task] = []
    status: Literal["agreed", "changed", "new", "dropped", "extra"] = "agreed"
    # "extra" = asked for AFTER the scope was approved, so it is quoted separately
    note: str = ""

    @property
    def likely_hours(self) -> float:
        return 0.0 if self.status == "dropped" else sum(t.hours_likely for t in self.tasks)


class ReviewFinding(BaseModel):
    severity: Literal["blocker", "warning"]
    message: str


class ScopePackage(BaseModel):
    project: str
    version: int = 1
    meetings: list[str]
    items: list[ScopeItem] = []
    questions: list[Question] = []
    findings: list[ReviewFinding] = []
    proposal_md: str = ""
    approval: Literal["draft", "approved"] = "draft"
    approved_by: str = ""
    prompt_versions: dict[str, str] = {}

    def total_hours(self, status: str | None = None) -> float:
        return round(sum(i.likely_hours for i in self.items if status is None or i.status == status), 1)


class ChangeEntry(BaseModel):
    kind: Literal["unchanged", "changed", "new", "dropped", "extra"]
    req_id: str
    title: str
    detail: str = ""
    hours_before: float = 0.0
    hours_after: float = 0.0
    evidence: str = ""


class ChangeReport(BaseModel):
    from_version: int
    to_version: int
    entries: list[ChangeEntry]

    def by_kind(self, kind: str) -> list[ChangeEntry]:
        return [e for e in self.entries if e.kind == kind]
