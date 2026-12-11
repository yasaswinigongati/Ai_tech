"""Small model client for the inbox agent. Task 2 has its own so it never imports Task 1 code.

INBOX_LLM=gemini (free, default) | claude | fake (tests).
Two tiers so cheap work (classify) can use a small model and hard work (draft) a bigger one.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

import httpx


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    by_step: dict[str, int] = field(default_factory=dict)


class LLM:
    name = "base"

    def __init__(self) -> None:
        self.usage = Usage()

    def complete(self, step: str, system: str, prompt: str, json_mode: bool = False) -> str:
        raise NotImplementedError

    def _record(self, step: str, i: int, o: int, t0: float) -> None:
        u = self.usage
        u.calls += 1
        u.input_tokens += i
        u.output_tokens += o
        u.seconds += time.time() - t0
        u.by_step[step] = u.by_step.get(step, 0) + 1


def _post(url: str, **kw) -> dict:
    delay = 2.0
    for attempt in range(4):
        try:
            r = httpx.post(url, timeout=90, **kw)
            r.raise_for_status()
            return r.json()
        except httpx.HTTPError:
            if attempt == 3:
                raise
            time.sleep(delay)
            delay *= 2
    raise RuntimeError("unreachable")


class Gemini(LLM):
    def __init__(self, model: str) -> None:
        super().__init__()
        self.model, self.name = model, f"gemini:{model}"
        self.key = os.environ["GEMINI_API_KEY"]

    def complete(self, step: str, system: str, prompt: str, json_mode: bool = False) -> str:
        t0 = time.time()
        cfg: dict = {"temperature": 0.2}
        if json_mode:
            cfg["responseMimeType"] = "application/json"
        d = _post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            params={"key": self.key},
            json={"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                  "systemInstruction": {"parts": [{"text": system}]}, "generationConfig": cfg},
        )
        m = d.get("usageMetadata", {})
        self._record(step, m.get("promptTokenCount", 0), m.get("candidatesTokenCount", 0), t0)
        return d["candidates"][0]["content"]["parts"][0]["text"]


class Claude(LLM):
    def __init__(self, model: str) -> None:
        super().__init__()
        self.model, self.name = model, f"claude:{model}"
        self.key = os.environ["ANTHROPIC_API_KEY"]

    def complete(self, step: str, system: str, prompt: str, json_mode: bool = False) -> str:
        t0 = time.time()
        if json_mode:
            system += "\nReply with one JSON object only. No prose."
        d = _post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"},
            json={"model": self.model, "max_tokens": 1500, "system": system,
                  "messages": [{"role": "user", "content": prompt}]},
        )
        u = d.get("usage", {})
        self._record(step, u.get("input_tokens", 0), u.get("output_tokens", 0), t0)
        return d["content"][0]["text"]


def make_llm(provider: str | None = None, model: str | None = None) -> LLM:
    provider = provider or os.getenv("INBOX_LLM", "gemini")
    if provider == "gemini":
        return Gemini(model or os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
    if provider == "claude":
        return Claude(model or os.getenv("CLAUDE_MODEL", "claude-haiku-5-5"))
    if provider == "fake":
        from .fakes import FakeLLM

        return FakeLLM()
    raise ValueError(f"unknown INBOX_LLM {provider!r}")
