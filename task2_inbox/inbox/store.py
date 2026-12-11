"""SQLite memory for the agent: drafts, what humans did with them, lessons, autonomy state."""
from __future__ import annotations

import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email_id TEXT, category TEXT, topic TEXT, draft_body TEXT, final_body TEXT,
    outcome TEXT,              -- pending | sent_as_is | edited | rewritten | auto_sent | rejected
    similarity REAL,           -- 1.0 = unchanged
    prompt_version TEXT, lessons_used TEXT, auto INTEGER DEFAULT 0,
    audit INTEGER DEFAULT 0,   -- auto-sent drafts a human is spot-checking
    created_at REAL, resolved_at REAL
);
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT, rule TEXT, source_draft_id INTEGER,
    status TEXT DEFAULT 'active',  -- active | disabled (undo button)
    created_at REAL
);
CREATE TABLE IF NOT EXISTS autonomy (
    category TEXT, topic TEXT, streak INTEGER DEFAULT 0,
    state TEXT DEFAULT 'supervised',   -- supervised | autonomous
    revoked_reason TEXT, updated_at REAL,
    PRIMARY KEY (category, topic)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, event TEXT, detail TEXT
);
"""


class Store:
    def __init__(self, path: str = "inbox.sqlite3") -> None:
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def log(self, event: str, **detail: object) -> None:
        self.conn.execute("INSERT INTO audit_log(ts,event,detail) VALUES (?,?,?)", (time.time(), event, json.dumps(detail)))
        self.conn.commit()

    # drafts
    def add_draft(self, d, auto: bool, audit: bool, outcome: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO drafts(email_id,category,topic,draft_body,outcome,prompt_version,lessons_used,auto,audit,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (d.email_id, d.category, d.topic, d.body, outcome, d.prompt_version,
             json.dumps(d.lessons_used), int(auto), int(audit), time.time()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def get_draft(self, draft_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()

    def resolve_draft(self, draft_id: int, outcome: str, final_body: str, similarity: float) -> None:
        self.conn.execute(
            "UPDATE drafts SET outcome=?, final_body=?, similarity=?, resolved_at=? WHERE id=?",
            (outcome, final_body, similarity, time.time(), draft_id),
        )
        self.conn.commit()

    # lessons
    def add_lesson(self, category: str, rule: str, draft_id: int) -> int:
        cur = self.conn.execute(
            "INSERT INTO lessons(category,rule,source_draft_id,created_at) VALUES (?,?,?,?)",
            (category, rule, draft_id, time.time()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def active_lessons(self, category: str, limit: int = 6) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM lessons WHERE status='active' AND category=? ORDER BY id DESC LIMIT ?", (category, limit)
        ).fetchall()

    def set_lesson_status(self, lesson_id: int, status: str) -> bool:
        cur = self.conn.execute("UPDATE lessons SET status=? WHERE id=?", (status, lesson_id))
        self.conn.commit()
        return cur.rowcount > 0

    # autonomy
    def get_autonomy(self, category: str, topic: str) -> sqlite3.Row:
        self.conn.execute("INSERT OR IGNORE INTO autonomy(category,topic,updated_at) VALUES (?,?,?)", (category, topic, time.time()))
        self.conn.commit()
        return self.conn.execute("SELECT * FROM autonomy WHERE category=? AND topic=?", (category, topic)).fetchone()

    def set_autonomy(self, category: str, topic: str, streak: int, state: str, reason: str | None = None) -> None:
        self.get_autonomy(category, topic)
        self.conn.execute(
            "UPDATE autonomy SET streak=?, state=?, revoked_reason=?, updated_at=? WHERE category=? AND topic=?",
            (streak, state, reason, time.time(), category, topic),
        )
        self.conn.commit()
