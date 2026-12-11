"""SQLite storage. One file, no server. Vectors are stored as float32 blobs."""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from typing import Iterator

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    url TEXT PRIMARY KEY,
    lastmod TEXT,
    content_hash TEXT,
    title TEXT,
    breadcrumb TEXT,
    status TEXT NOT NULL DEFAULT 'active',   -- active | removed
    fetched_at REAL
);
-- The crawl queue is what makes the first read resumable after a crash.
CREATE TABLE IF NOT EXISTS queue (
    url TEXT PRIMARY KEY,
    state TEXT NOT NULL DEFAULT 'pending',   -- pending | done | failed
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at REAL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    kind TEXT NOT NULL,                      -- text | image | expert
    content TEXT NOT NULL,
    image_url TEXT,
    embedding BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_url ON chunks(url);
CREATE TABLE IF NOT EXISTS images (
    image_url TEXT NOT NULL,
    page_url TEXT NOT NULL,
    alt TEXT,
    caption TEXT,
    PRIMARY KEY (image_url, page_url)
);
CREATE TABLE IF NOT EXISTS expert_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',     -- open | answered
    answer TEXT,
    created_at REAL,
    answered_at REAL
);
CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL, added INTEGER, updated INTEGER, removed INTEGER, unchanged INTEGER
);
"""


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ---- queue (resumable crawl) ----
    def enqueue(self, urls: list[str]) -> None:
        with self.tx() as c:
            c.executemany(
                "INSERT OR IGNORE INTO queue(url, state, updated_at) VALUES (?, 'pending', ?)",
                [(u, time.time()) for u in urls],
            )

    def next_pending(self, limit: int) -> list[str]:
        rows = self.conn.execute(
            "SELECT url FROM queue WHERE state='pending' ORDER BY url LIMIT ?", (limit,)
        ).fetchall()
        return [r["url"] for r in rows]

    def mark(self, url: str, state: str, error: str | None = None) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE queue SET state=?, last_error=?, attempts=attempts+?, updated_at=? WHERE url=?",
                (state, error, 1 if state == "failed" else 0, time.time(), url),
            )

    def requeue_failed(self, max_attempts: int) -> int:
        with self.tx() as c:
            cur = c.execute(
                "UPDATE queue SET state='pending' WHERE state='failed' AND attempts < ?",
                (max_attempts,),
            )
            return cur.rowcount

    # ---- pages and chunks ----
    def active_pages(self) -> dict[str, sqlite3.Row]:
        rows = self.conn.execute("SELECT * FROM pages WHERE status='active'").fetchall()
        return {r["url"]: r for r in rows}

    def replace_page(
        self,
        url: str,
        lastmod: str | None,
        content_hash: str,
        title: str,
        breadcrumb: str,
        chunks: list[tuple[str, str, str | None, np.ndarray]],
        images: list[tuple[str, str, str]],
    ) -> None:
        """Atomically swap a page's old chunks for new ones."""
        with self.tx() as c:
            c.execute("DELETE FROM chunks WHERE url=? AND kind != 'expert'", (url,))
            c.execute("DELETE FROM images WHERE page_url=?", (url,))
            c.execute(
                "INSERT INTO pages(url,lastmod,content_hash,title,breadcrumb,status,fetched_at) "
                "VALUES (?,?,?,?,?,'active',?) ON CONFLICT(url) DO UPDATE SET "
                "lastmod=excluded.lastmod, content_hash=excluded.content_hash, title=excluded.title, "
                "breadcrumb=excluded.breadcrumb, status='active', fetched_at=excluded.fetched_at",
                (url, lastmod, content_hash, title, breadcrumb, time.time()),
            )
            for kind, content, image_url, emb in chunks:
                c.execute(
                    "INSERT INTO chunks(url,kind,content,image_url,embedding) VALUES (?,?,?,?,?)",
                    (url, kind, content, image_url, emb.astype(np.float32).tobytes()),
                )
            for image_url, alt, caption in images:
                c.execute(
                    "INSERT OR REPLACE INTO images(image_url,page_url,alt,caption) VALUES (?,?,?,?)",
                    (image_url, url, alt, caption),
                )

    def remove_page(self, url: str) -> None:
        """A removed article must never appear in answers: drop its chunks, keep a tombstone."""
        with self.tx() as c:
            c.execute("DELETE FROM chunks WHERE url=? AND kind != 'expert'", (url,))
            c.execute("DELETE FROM images WHERE page_url=?", (url,))
            c.execute("UPDATE pages SET status='removed' WHERE url=?", (url,))
            c.execute("DELETE FROM queue WHERE url=?", (url,))

    def all_chunks(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT c.id, c.url, c.kind, c.content, c.image_url, c.embedding, "
            "COALESCE(p.title, 'Expert answer') AS title "
            "FROM chunks c LEFT JOIN pages p ON p.url = c.url "
            "WHERE c.kind = 'expert' OR p.status = 'active'"
        ).fetchall()

    def stats(self) -> dict[str, int]:
        q = lambda s: self.conn.execute(s).fetchone()[0]  # noqa: E731
        return {
            "pages_active": q("SELECT COUNT(*) FROM pages WHERE status='active'"),
            "pages_removed": q("SELECT COUNT(*) FROM pages WHERE status='removed'"),
            "chunks": q("SELECT COUNT(*) FROM chunks"),
            "images": q("SELECT COUNT(*) FROM images"),
            "queue_pending": q("SELECT COUNT(*) FROM queue WHERE state='pending'"),
            "queue_failed": q("SELECT COUNT(*) FROM queue WHERE state='failed'"),
            "expert_tasks_open": q("SELECT COUNT(*) FROM expert_tasks WHERE status='open'"),
        }
