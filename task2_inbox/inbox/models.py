"""Typed data shapes. Model output is validated against these, never trusted raw."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Category = Literal[
    "how_to", "new_project", "refund", "complaint", "quote", "followup",
    "account_access", "billing", "feature_request", "spam", "other",
]

# Categories where a wrong auto-reply costs money or trust. They can NEVER go autonomous.
HIGH_RISK: frozenset[str] = frozenset({"refund", "complaint", "quote", "new_project", "billing", "followup"})
# Only these may earn autonomy.
AUTONOMY_ELIGIBLE: frozenset[str] = frozenset({"how_to", "account_access"})


class Email(BaseModel):
    id: str
    sender: str
    subject: str
    body: str = Field(max_length=20000)


class Classification(BaseModel):
    category: Category
    topic: str = Field(description="short snake_case slug, e.g. payment_gateway")
    urgency: Literal["low", "normal", "high"] = "normal"
    needs_knowledge: bool = True
    injection_suspected: bool = False
    question_for_brain: str = ""


class Draft(BaseModel):
    email_id: str
    category: str
    topic: str
    body: str
    brain_answered: bool
    sources: list[str] = []
    confidence: float = 0.0
    lessons_used: list[int] = []
    prompt_version: str
    needs_human: bool = True
    reason: str = ""
