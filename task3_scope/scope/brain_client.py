"""The only door to Task 1: its HTTP API. Retries, timeouts, and a typed result."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx


@dataclass
class BrainAnswer:
    answer: str
    can_answer: bool
    confidence: float
    sources: list[str] = field(default_factory=list)


class Brain(Protocol):
    def ask(self, question: str) -> BrainAnswer: ...


class HttpBrain:
    def __init__(self, base_url: str | None = None, client: httpx.Client | None = None) -> None:
        self.base = (base_url or os.getenv("BRAIN_URL", "http://localhost:8001")).rstrip("/")
        self.client = client or httpx.Client(timeout=60)

    def ask(self, question: str) -> BrainAnswer:
        delay = 1.0
        for attempt in range(3):
            try:
                r = self.client.post(f"{self.base}/ask", json={"question": question})
                r.raise_for_status()
                d = r.json()
                return BrainAnswer(d["answer"], d["can_answer"], d["confidence"], [s["url"] for s in d["sources"]])
            except (httpx.HTTPError, KeyError):
                if attempt == 2:
                    # Brain down must not crash the inbox: degrade to "no facts", human takes over.
                    return BrainAnswer("", False, 0.0, [])
                time.sleep(delay)
                delay *= 2
        return BrainAnswer("", False, 0.0, [])
