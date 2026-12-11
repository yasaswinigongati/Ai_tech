"""Long transcripts: split on speaker turns, keep overlap, and verify quotes against the source.

Why chunk: a 90-minute meeting is ~15k words. One giant prompt loses details in the middle and
costs more. Small overlapping chunks each get a focused read (map step); results are merged after.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

TURN = re.compile(r"^\s*\[?([A-Za-z][\w .'-]{0,40})\]?\s*:\s*(.*)$")


@dataclass
class Turn:
    speaker: str
    text: str


def parse_turns(raw: str) -> list[Turn]:
    """'Name: words' lines. Lines without a speaker continue the previous turn."""
    turns: list[Turn] = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        m = TURN.match(line)
        if m:
            turns.append(Turn(m.group(1).strip(), m.group(2).strip()))
        elif turns:
            turns[-1].text += " " + line.strip()
        else:
            turns.append(Turn("Unknown", line.strip()))
    return turns


def chunk_turns(turns: list[Turn], max_chars: int = 6000, overlap_turns: int = 2) -> list[list[Turn]]:
    chunks: list[list[Turn]] = []
    cur: list[Turn] = []
    size = 0
    for t in turns:
        n = len(t.speaker) + len(t.text) + 3
        if cur and size + n > max_chars:
            chunks.append(cur)
            cur = cur[-overlap_turns:] if overlap_turns else []
            size = sum(len(x.speaker) + len(x.text) + 3 for x in cur)
        cur.append(t)
        size += n
    if cur:
        chunks.append(cur)
    return chunks


def render(turns: list[Turn]) -> str:
    return "\n".join(f"{t.speaker}: {t.text}" for t in turns)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", re.sub(r"\s+", " ", s.lower())).strip()


def quote_in_transcript(quote: str, transcript: str) -> bool:
    """Evidence must be real. A quote the model made up fails this and is flagged."""
    q = _norm(quote)
    return len(q) >= 8 and q in _norm(transcript)
