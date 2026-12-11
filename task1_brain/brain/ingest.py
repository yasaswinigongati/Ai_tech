"""Turn fetched articles into searchable memory, and keep that memory fresh.

Two entry points:
  * `initial_crawl`  - first full read. Resumable, polite, one batch at a time.
  * `daily_sync`     - compare sitemap to memory. Only touch what changed.
"""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass

import numpy as np

from .config import Settings
from .crawler import Article, PoliteFetcher, SitemapEntry, chunk_text, extract_article
from .db import Database
from .llm import LLM, Embedder

log = logging.getLogger("brain.ingest")
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
MAX_IMAGE_BYTES = 4_000_000


@dataclass
class SyncReport:
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    failed: int = 0

    def as_dict(self) -> dict[str, int]:
        return self.__dict__.copy()


class Ingestor:
    def __init__(self, s: Settings, db: Database, llm: LLM, emb: Embedder, fetcher: PoliteFetcher) -> None:
        self.s, self.db, self.llm, self.emb, self.fetcher = s, db, llm, emb, fetcher

    # ---------- one page ----------
    async def _caption_images(self, art: Article) -> list[tuple[str, str, str]]:
        """Return (image_url, alt, caption) for informative images. Decorative ones are skipped."""
        out: list[tuple[str, str, str]] = []
        for img_url, alt in art.images[: self.s.max_images_per_page]:
            try:
                r = await self.fetcher.get(img_url)
                mime = r.headers.get("content-type", "").split(";")[0].strip()
                if r.status_code >= 400 or mime not in IMAGE_TYPES or len(r.content) > MAX_IMAGE_BYTES:
                    continue
                caption = self.llm.caption_image(r.content, mime, art.title).strip()
            except Exception as exc:  # noqa: BLE001 - one bad image must not lose the article
                log.warning("image skipped %s: %s", img_url, exc)
                continue
            if caption.upper().startswith("DECORATIVE"):
                continue
            out.append((img_url, alt, caption))
        return out

    async def ingest_article(self, art: Article, lastmod: str | None) -> None:
        header = f"{art.title}\n{art.breadcrumb}".strip()
        pieces = chunk_text(art.text, self.s.chunk_chars)
        images = await self._caption_images(art)
        rows: list[tuple[str, str, str | None]] = [("text", f"{header}\n\n{p}", None) for p in pieces]
        for img_url, alt, caption in images:
            rows.append(("image", f"{header}\n\n[Screenshot] {caption}" + (f" (alt: {alt})" if alt else ""), img_url))
        vecs = self.emb.embed([r[1] for r in rows])
        self.db.replace_page(
            art.url, lastmod, art.content_hash, art.title, art.breadcrumb,
            [(k, c, iu, vecs[i]) for i, (k, c, iu) in enumerate(rows)],
            images,
        )

    async def _process_url(self, url: str, lastmod: str | None) -> str:
        """Fetch + ingest one URL. Returns 'added' | 'updated' | 'unchanged' | 'gone' | 'skipped'."""
        r = await self.fetcher.get(url)
        if r.status_code in (404, 410):
            return "gone"
        art = extract_article(url, r.text)
        if art is None:
            return "skipped"
        known = self.db.active_pages().get(url)
        if known is not None and known["content_hash"] == art.content_hash:
            return "unchanged"
        await self.ingest_article(art, lastmod)
        return "updated" if known is not None else "added"

    # ---------- first full read ----------
    async def initial_crawl(self, limit: int | None = None, batch: int = 20) -> SyncReport:
        """Resumable. Safe to Ctrl-C and run again: finished URLs are never re-fetched."""
        rep = SyncReport()
        await self.fetcher.load_robots(self.s.sitemap_url)
        entries = await self.fetcher.sitemap_entries(self.s.sitemap_url)
        lastmods = {e.url: e.lastmod for e in entries}
        self.db.enqueue([e.url for e in entries])
        self.db.requeue_failed(self.s.max_retries)
        done = 0
        while True:
            urls = self.db.next_pending(batch)
            if not urls or (limit is not None and done >= limit):
                break
            for url in urls:
                try:
                    res = await self._process_url(url, lastmods.get(url))
                    self.db.mark(url, "done")
                    if res in ("added", "updated"):
                        setattr(rep, res, getattr(rep, res) + 1)
                    elif res == "unchanged":
                        rep.unchanged += 1
                except Exception as exc:  # noqa: BLE001 - record and continue
                    log.error("failed %s: %s", url, exc)
                    self.db.mark(url, "failed", str(exc)[:300])
                    rep.failed += 1
                done += 1
                if limit is not None and done >= limit:
                    break
            log.info("progress: %s", self.db.stats())
        return rep

    # ---------- daily freshness ----------
    async def daily_sync(self) -> SyncReport:
        """Diff the sitemap against memory. Fetch only new or changed pages.

        added   = in sitemap, not in memory
        updated = lastmod changed (then confirmed by content hash)
        removed = in memory, gone from sitemap (or the page now returns 404/410)
        """
        rep = SyncReport()
        t0 = time.time()
        await self.fetcher.load_robots(self.s.sitemap_url)
        entries = await self.fetcher.sitemap_entries(self.s.sitemap_url)
        if not entries:
            raise RuntimeError("Sitemap returned zero pages; refusing to delete everything.")
        current: dict[str, SitemapEntry] = {e.url: e for e in entries}
        known = self.db.active_pages()
        # Safety valve: a broken sitemap must not wipe the memory.
        gone = [u for u in known if u not in current]
        if known and len(gone) > 0.5 * len(known):
            raise RuntimeError(f"{len(gone)}/{len(known)} pages vanished from sitemap; aborting as suspicious.")
        for url in gone:
            self.db.remove_page(url)
            rep.removed += 1
        for url, entry in current.items():
            prev = known.get(url)
            if prev is not None and entry.lastmod and prev["lastmod"] == entry.lastmod:
                rep.unchanged += 1
                continue
            try:
                res = await self._process_url(url, entry.lastmod)
            except Exception as exc:  # noqa: BLE001
                log.error("sync failed %s: %s", url, exc)
                rep.failed += 1
                continue
            if res == "gone":
                if prev is not None:
                    self.db.remove_page(url)
                    rep.removed += 1
            elif res in ("added", "updated"):
                setattr(rep, res, getattr(rep, res) + 1)
            else:
                rep.unchanged += 1
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO sync_runs(started_at,added,updated,removed,unchanged) VALUES (?,?,?,?,?)",
                (t0, rep.added, rep.updated, rep.removed, rep.unchanged),
            )
        return rep


def add_expert_answer(db: Database, emb: Embedder, question: str, answer: str) -> None:
    """Expert answers become first-class memory (kind='expert') so the next asker gets them."""
    text = f"Q: {question}\nA: {answer}"
    vec = emb.embed([text])[0]
    with db.tx() as c:
        c.execute(
            "INSERT INTO chunks(url,kind,content,image_url,embedding) VALUES (?,?,?,?,?)",
            (f"expert://{hashlib.sha1(question.encode()).hexdigest()[:10]}", "expert", text, None, vec.astype(np.float32).tobytes()),
        )
