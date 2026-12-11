"""Answering: retrieve, answer from sources only, cite, or say "I don't know" and open an expert task."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

import numpy as np

from .config import Settings
from .db import Database
from .ingest import add_expert_answer
from .llm import LLM, Embedder

PROMPT_VERSION = "qa-v2"  # bump when the prompt changes; evals record it

SYSTEM = (
    "You answer questions for a software help center using ONLY the numbered sources. "
    "Rules: (1) If the sources do not clearly contain the answer, set can_answer=false. "
    "Never guess and never use outside knowledge. (2) Screenshot sources are marked [Screenshot]; "
    "use them when they hold the answer. (3) List the numbers of the sources you actually used. "
    "(4) Be short and concrete: steps as a numbered list. "
    'Reply as JSON: {"can_answer": bool, "answer": string, "used_sources": [int]}'
)


@dataclass
class Source:
    n: int
    url: str
    title: str
    kind: str
    score: float
    snippet: str
    image_url: str | None = None


@dataclass
class Answer:
    answer: str
    can_answer: bool
    sources: list[Source] = field(default_factory=list)
    confidence: float = 0.0
    expert_task_id: int | None = None
    prompt_version: str = PROMPT_VERSION

    def as_dict(self) -> dict:
        d = self.__dict__.copy()
        d["sources"] = [s.__dict__ for s in self.sources]
        return d


class QA:
    def __init__(self, s: Settings, db: Database, llm: LLM, emb: Embedder) -> None:
        self.s, self.db, self.llm, self.emb = s, db, llm, emb

    def retrieve(self, question: str, k: int | None = None) -> list[Source]:
        rows = self.db.all_chunks()
        if not rows:
            return []
        mat = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
        q = self.emb.embed([question])[0]
        scores = mat @ q
        order = np.argsort(-scores)[: k or self.s.top_k]
        return [
            Source(n=i + 1, url=rows[j]["url"], title=rows[j]["title"], kind=rows[j]["kind"],
                   score=round(float(scores[j]), 4), snippet=rows[j]["content"][:600],
                   image_url=rows[j]["image_url"])
            for i, j in enumerate(order)
        ]

    def ask(self, question: str, create_task: bool = True) -> Answer:
        sources = self.retrieve(question)
        best = sources[0].score if sources else 0.0
        if not sources or best < self.s.min_score:
            return self._unknown(question, sources, best, create_task)
        context = "\n\n".join(f"[{s.n}] ({s.title})\n{s.snippet}" for s in sources)
        raw = self.llm.generate(SYSTEM, f"Sources:\n{context}\n\nQuestion: {question}", json_mode=True)
        try:
            data = json.loads(_strip_fence(raw))
            can = data["can_answer"]
            text = data["answer"]
            if not isinstance(can, bool) or not isinstance(text, str):
                raise ValueError("can_answer and answer have invalid types")
            text = text.strip()
            used = {int(x) for x in data.get("used_sources", [])}
        except (json.JSONDecodeError, KeyError, ValueError, TypeError):
            return self._unknown(question, sources, best, create_task)  # unparseable = do not trust
        if not can or not text:
            return self._unknown(question, sources, best, create_task)
        cited = [s for s in sources if s.n in used] or sources[:1]
        return Answer(answer=text, can_answer=True, sources=cited, confidence=best)

    def _unknown(self, question: str, sources: list[Source], best: float, create_task: bool) -> Answer:
        task_id = self.create_expert_task(question) if create_task else None
        return Answer(
            answer="I don't know the answer to that from the help center. I've sent it to a human expert.",
            can_answer=False, sources=sources[:2], confidence=best, expert_task_id=task_id,
        )

    # ---- human expert loop ----
    def create_expert_task(self, question: str) -> int:
        with self.db.tx() as c:
            dup = c.execute("SELECT id FROM expert_tasks WHERE question=? AND status='open'", (question,)).fetchone()
            if dup:
                return int(dup["id"])
            cur = c.execute("INSERT INTO expert_tasks(question, created_at) VALUES (?, ?)", (question, time.time()))
            return int(cur.lastrowid)

    def answer_expert_task(self, task_id: int, answer: str) -> bool:
        row = self.db.conn.execute("SELECT question, status FROM expert_tasks WHERE id=?", (task_id,)).fetchone()
        if row is None or row["status"] != "open":
            return False
        add_expert_answer(self.db, self.emb, row["question"], answer)
        with self.db.tx() as c:
            c.execute("UPDATE expert_tasks SET status='answered', answer=?, answered_at=? WHERE id=?",
                      (answer, time.time(), task_id))
        return True


def _strip_fence(s: str) -> str:
    s = s.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s
        s = s.rsplit("```", 1)[0]
    return s.strip()
