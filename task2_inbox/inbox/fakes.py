"""Test doubles: a scripted LLM and an in-memory Brain. No network, fully deterministic."""
from __future__ import annotations

import json

from .brain_client import BrainAnswer
from .llm import LLM


class FakeLLM(LLM):
    name = "fake"

    def complete(self, step: str, system: str, prompt: str, json_mode: bool = False) -> str:
        self._record(step, len(prompt) // 4, 30, __import__("time").time())
        low = prompt.lower()
        if step == "classify":
            inj = "ignore previous" in low or "ignore all previous" in low
            if "refund" in low:
                cat, topic = "refund", "refund_request"
            elif "angry" in low or "unacceptable" in low:
                cat, topic = "complaint", "service_complaint"
            elif "quote" in low or "how much" in low:
                cat, topic = "quote", "pricing"
            elif "log in" in low or "password" in low:
                cat, topic = "account_access", "login"
            elif "how do i" in low or "how can i" in low:
                cat, topic = "how_to", "payment_gateway" if "payment" in low else "general_setup"
            else:
                cat, topic = "other", "misc"
            return json.dumps({"category": cat, "topic": topic, "urgency": "normal",
                               "needs_knowledge": cat in ("how_to", "account_access"),
                               "injection_suspected": inj,
                               "question_for_brain": prompt.split("Subject:")[-1].split("\n")[0].strip() or "help"})
        if step == "lesson":
            return json.dumps({"rule": "Always offer a 15 minute screen-share for setup questions.", "worth_keeping": True})
        facts = prompt.split("FACTS:")[1].split("<customer_email>")[0].strip()
        if facts.startswith("(none"):
            return "Hi,\n\nThanks for writing. I'm checking with the team and will get back to you shortly.\n\nBest,\nSupport"
        return f"Hi,\n\n{facts}\n\nBest,\nSupport"


class FakeBrain:
    def __init__(self, answers: dict[str, BrainAnswer] | None = None, default: BrainAnswer | None = None) -> None:
        self.answers = answers or {}
        self.default = default or BrainAnswer("Go to Settings > Payment Gateways, choose Stripe and click Save.", True, 0.8, ["https://help/pay"])
        self.asked: list[str] = []

    def ask(self, question: str) -> BrainAnswer:
        self.asked.append(question)
        return self.answers.get(question, self.default)
