"""One interface for every model. Swap providers with BRAIN_LLM=gemini|claude|ollama|fake.

Why: the brief wants Claude at the centre but also a free stack. Every call site uses
`LLM.generate` / `LLM.caption_image`, so the eval harness can run the exact same
questions on each backend and compare quality, cost and speed.
"""
from __future__ import annotations

import base64
import hashlib
import os
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx
import numpy as np

from .config import Settings


@dataclass
class Usage:
    """Running totals so evals can report cost and speed per task."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    log: list[dict] = field(default_factory=list)

    def add(self, i: int, o: int, s: float) -> None:
        self.calls += 1
        self.input_tokens += i
        self.output_tokens += o
        self.seconds += s


class LLM(Protocol):
    name: str
    usage: Usage

    def generate(self, system: str, prompt: str, json_mode: bool = False) -> str: ...
    def caption_image(self, image_bytes: bytes, mime: str, hint: str) -> str: ...


def _retry(fn, attempts: int = 4):
    delay = 2.0
    for i in range(attempts):
        try:
            return fn()
        except (httpx.HTTPError, KeyError) as exc:
            if i == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2
            _ = exc


class GeminiLLM:
    """Google Gemini free tier. Free keys: https://aistudio.google.com/apikey"""

    def __init__(self, s: Settings) -> None:
        self.name = f"gemini:{s.gemini_model}"
        self.model = s.gemini_model
        self.key = os.environ["GEMINI_API_KEY"]
        self.usage = Usage()

    def _call(self, parts: list[dict], system: str, json_mode: bool) -> str:
        body: dict = {
            "contents": [{"role": "user", "parts": parts}],
            "systemInstruction": {"parts": [{"text": system}]},
            "generationConfig": {"temperature": 0.1},
        }
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        t0 = time.time()

        def go() -> dict:
            r = httpx.post(url, params={"key": self.key}, json=body, timeout=60)
            r.raise_for_status()
            return r.json()

        data = _retry(go)
        meta = data.get("usageMetadata", {})
        self.usage.add(meta.get("promptTokenCount", 0), meta.get("candidatesTokenCount", 0), time.time() - t0)
        return data["candidates"][0]["content"]["parts"][0]["text"]

    def generate(self, system: str, prompt: str, json_mode: bool = False) -> str:
        return self._call([{"text": prompt}], system, json_mode)

    def caption_image(self, image_bytes: bytes, mime: str, hint: str) -> str:
        parts = [
            {"inline_data": {"mime_type": mime, "data": base64.b64encode(image_bytes).decode()}},
            {"text": CAPTION_PROMPT.format(hint=hint)},
        ]
        return self._call(parts, "You describe help-center screenshots precisely.", False)


class ClaudeLLM:
    """Anthropic API. Needs ANTHROPIC_API_KEY (paid). Used for the final model comparison."""

    def __init__(self, s: Settings) -> None:
        self.name = f"claude:{s.claude_model}"
        self.model = s.claude_model
        self.key = os.environ["ANTHROPIC_API_KEY"]
        self.usage = Usage()

    def _call(self, content: list[dict] | str, system: str) -> str:
        t0 = time.time()

        def go() -> dict:
            r = httpx.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                json={"model": self.model, "max_tokens": 1500, "system": system,
                      "messages": [{"role": "user", "content": content}]},
                timeout=90,
            )
            r.raise_for_status()
            return r.json()

        data = _retry(go)
        u = data.get("usage", {})
        self.usage.add(u.get("input_tokens", 0), u.get("output_tokens", 0), time.time() - t0)
        return data["content"][0]["text"]

    def generate(self, system: str, prompt: str, json_mode: bool = False) -> str:
        if json_mode:
            system += "\nReply with one JSON object only. No prose."
        return self._call(prompt, system)

    def caption_image(self, image_bytes: bytes, mime: str, hint: str) -> str:
        content = [
            {"type": "image", "source": {"type": "base64", "media_type": mime,
                                         "data": base64.b64encode(image_bytes).decode()}},
            {"type": "text", "text": CAPTION_PROMPT.format(hint=hint)},
        ]
        return self._call(content, "You describe help-center screenshots precisely.")


class OllamaLLM:
    """Local, offline, free. Needs `ollama serve` and a pulled model."""

    def __init__(self, s: Settings) -> None:
        self.name = f"ollama:{s.ollama_model}"
        self.model = s.ollama_model
        self.url = s.ollama_url
        self.usage = Usage()

    def _chat(self, messages: list[dict], json_mode: bool) -> str:
        t0 = time.time()

        def go() -> dict:
            r = httpx.post(
                f"{self.url}/api/chat",
                json={"model": self.model, "messages": messages, "stream": False,
                      **({"format": "json"} if json_mode else {})},
                timeout=300,
            )
            r.raise_for_status()
            return r.json()

        data = _retry(go)
        self.usage.add(data.get("prompt_eval_count", 0), data.get("eval_count", 0), time.time() - t0)
        return data["message"]["content"]

    def generate(self, system: str, prompt: str, json_mode: bool = False) -> str:
        return self._chat([{"role": "system", "content": system}, {"role": "user", "content": prompt}], json_mode)

    def caption_image(self, image_bytes: bytes, mime: str, hint: str) -> str:
        return self._chat(
            [{"role": "user", "content": CAPTION_PROMPT.format(hint=hint),
              "images": [base64.b64encode(image_bytes).decode()]}],
            False,
        )


class FakeLLM:
    """Deterministic stand-in so unit tests run with no network and no key."""

    name = "fake"

    def __init__(self, *_: object) -> None:
        self.usage = Usage()

    def generate(self, system: str, prompt: str, json_mode: bool = False) -> str:
        self.usage.add(len(prompt) // 4, 20, 0.0)
        if json_mode:
            return '{"answer": "fake answer", "used_sources": [1], "can_answer": true}'
        return "fake answer"

    def caption_image(self, image_bytes: bytes, mime: str, hint: str) -> str:
        self.usage.add(100, 20, 0.0)
        return f"Screenshot related to: {hint}"


CAPTION_PROMPT = (
    "This image is from a help-center article about: {hint}\n"
    "In 2-3 sentences say what the screenshot shows: the screen or page name, the "
    "settings, buttons, fields or values visible, and what step it illustrates. "
    "Copy any visible label text exactly. If it is only decoration (logo, icon, banner), "
    "reply with exactly: DECORATIVE"
)


def make_llm(s: Settings) -> LLM:
    table = {"gemini": GeminiLLM, "claude": ClaudeLLM, "ollama": OllamaLLM, "fake": FakeLLM}
    if s.llm_provider not in table:
        raise ValueError(f"Unknown BRAIN_LLM '{s.llm_provider}'. Use one of {sorted(table)}")
    return table[s.llm_provider](s)  # type: ignore[arg-type]


# ---------------- embeddings (always local and free) ----------------
class Embedder:
    """fastembed (ONNX, CPU). Falls back to a hashing embedder if the model can't load,
    so tests and offline demos still run. The fallback is much weaker; evals must say which was used."""

    def __init__(self, model: str, force_hash: bool = False) -> None:
        self.dim = 384
        self.kind = "hash"
        self._model = None
        if not force_hash:
            try:
                from fastembed import TextEmbedding

                self._model = TextEmbedding(model_name=model)
                self.kind = f"fastembed:{model}"
            except Exception:  # noqa: BLE001 - any load failure means fall back
                self._model = None

    def embed(self, texts: list[str]) -> np.ndarray:
        if self._model is not None:
            vecs = np.array(list(self._model.embed(texts)), dtype=np.float32)
        else:
            vecs = np.stack([self._hash_vec(t) for t in texts])
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        return vecs / np.maximum(norms, 1e-9)

    def _hash_vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for tok in text.lower().split():
            h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0 if (h >> 8) & 1 else -1.0
        return v
