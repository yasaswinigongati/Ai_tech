"""Scripted model for tests: each step returns canned JSON, or calls a function of the prompt."""
from __future__ import annotations

import json
import time
from typing import Callable

from .brain_client import BrainAnswer
from .llm import LLM

Reply = str | dict | Callable[[str], "str | dict"]


class ScriptedLLM(LLM):
    name = "scripted"

    def __init__(self, replies: dict[str, Reply]) -> None:
        super().__init__()
        self.replies = replies
        self.calls: list[tuple[str, str]] = []

    def complete(self, step: str, system: str, prompt: str, json_mode: bool = False) -> str:
        self.calls.append((step, prompt))
        self._record(step, len(prompt) // 4, 50, time.time())
        r = self.replies[step]
        out = r(prompt) if callable(r) else r
        return out if isinstance(out, str) else json.dumps(out)

    def count(self, step: str) -> int:
        return sum(1 for s, _ in self.calls if s == step)


class FakeBrain:
    def __init__(self, table: dict[str, BrainAnswer] | None = None) -> None:
        self.table = table or {}
        self.asked: list[str] = []

    def ask(self, question: str) -> BrainAnswer:
        self.asked.append(question)
        for key, ans in self.table.items():
            if key.lower() in question.lower():
                return ans
        return BrainAnswer("", False, 0.0, [])


class FakeLLM(ScriptedLLM):
    """Used when SCOPE_LLM=fake so the API can start with no key. Replies are empty on purpose."""

    def __init__(self) -> None:
        super().__init__({})
