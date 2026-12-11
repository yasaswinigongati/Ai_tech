"""Polite, resumable fetching and HTML parsing.

Politeness rules (each one answers "what if the server is small?"):
  * Obey robots.txt, including Crawl-delay.
  * One request at a time by default, with a pause after every request.
  * On 429/5xx: wait (honour Retry-After) and retry with exponential backoff.
  * Every URL lives in a queue table. If the process dies halfway, restart and it
    continues from the pending rows. Nothing is fetched twice.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from .config import Settings

NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


@dataclass(frozen=True)
class SitemapEntry:
    url: str
    lastmod: str | None


@dataclass
class Article:
    url: str
    title: str
    breadcrumb: str
    text: str
    images: list[tuple[str, str]]  # (absolute image url, alt text)

    @property
    def content_hash(self) -> str:
        blob = self.title + "\n" + self.text + "\n" + "\n".join(u for u, _ in self.images)
        return hashlib.sha256(blob.encode()).hexdigest()


def parse_sitemap(xml_text: str) -> tuple[list[SitemapEntry], list[str]]:
    """Return (page entries, child sitemap urls). Handles both <urlset> and <sitemapindex>."""
    root = ET.fromstring(xml_text)
    pages: list[SitemapEntry] = []
    children: list[str] = []
    for el in root.findall("sm:url", NS) or root.findall("url"):
        loc = el.find("sm:loc", NS) if el.find("sm:loc", NS) is not None else el.find("loc")
        mod = el.find("sm:lastmod", NS) if el.find("sm:lastmod", NS) is not None else el.find("lastmod")
        if loc is not None and loc.text:
            pages.append(SitemapEntry(loc.text.strip(), mod.text.strip() if mod is not None and mod.text else None))
    for el in root.findall("sm:sitemap", NS) or root.findall("sitemap"):
        loc = el.find("sm:loc", NS) if el.find("sm:loc", NS) is not None else el.find("loc")
        if loc is not None and loc.text:
            children.append(loc.text.strip())
    return pages, children


def extract_article(url: str, html: str) -> Article | None:
    """Pull title, breadcrumb, readable text and images out of a help-center page.

    Help-center themes differ, so we try common article containers first and fall
    back to <body>. Returns None for pages with almost no text (index pages, errors)."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form", "noscript"]):
        tag.decompose()
    h1 = soup.find("h1")
    title = (h1.get_text(" ", strip=True) if h1 else (soup.title.get_text(strip=True) if soup.title else url))
    crumbs = [a.get_text(" ", strip=True) for a in soup.select(".breadcrumb a, .breadcrumbs a, nav[aria-label=breadcrumb] a")]
    container = (
        soup.select_one("article, .article-body, .article-content, .kb-article, #article, main, .content")
        or soup.body
    )
    if container is None:
        return None
    images: list[tuple[str, str]] = []
    for img in container.find_all("img"):
        src = img.get("src") or img.get("data-src")
        if not src or src.startswith("data:"):
            continue
        images.append((urljoin(url, src), (img.get("alt") or "").strip()))
    # Keep headings and list structure readable in plain text.
    for li in container.find_all("li"):
        li.insert_before("\n- ")
    for h in container.find_all(re.compile("^h[1-6]$")):
        h.insert_before("\n\n## ")
        h.insert_after("\n")
    text = re.sub(r"[ \t]+", " ", container.get_text(" ")).strip()
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    if len(text) < 80:
        return None
    return Article(url=url, title=title, breadcrumb=" > ".join(crumbs), text=text, images=_dedupe(images))


def _dedupe(items: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: set[str] = set()
    out = []
    for u, a in items:
        if u not in seen:
            seen.add(u)
            out.append((u, a))
    return out


def chunk_text(text: str, max_chars: int) -> list[str]:
    """Split on paragraph boundaries so a step list is not cut in half."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    cur = ""
    for p in paras:
        if cur and len(cur) + len(p) + 2 > max_chars:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    # A single huge paragraph still has to be split.
    out: list[str] = []
    for c in chunks:
        while len(c) > max_chars * 1.5:
            out.append(c[:max_chars])
            c = c[max_chars:]
        out.append(c)
    return out


class PoliteFetcher:
    def __init__(self, s: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.s = s
        self.client = client or httpx.AsyncClient(
            headers={"User-Agent": s.user_agent}, follow_redirects=True, timeout=30
        )
        self.delay = s.crawl_delay_s
        self.sem = asyncio.Semaphore(s.crawl_concurrency)
        self._robots: robotparser.RobotFileParser | None = None

    async def load_robots(self, any_url: str) -> None:
        p = urlparse(any_url)
        robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
        rp = robotparser.RobotFileParser()
        try:
            r = await self.client.get(robots_url)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except httpx.HTTPError:
            rp.parse([])
        self._robots = rp
        crawl_delay = rp.crawl_delay(self.s.user_agent) or rp.crawl_delay("*")
        if crawl_delay:
            self.delay = max(self.delay, float(crawl_delay))

    def allowed(self, url: str) -> bool:
        return True if self._robots is None else self._robots.can_fetch(self.s.user_agent, url)

    async def get(self, url: str) -> httpx.Response:
        """GET with politeness, retries and backoff. Raises after max_retries."""
        if not self.allowed(url):
            raise PermissionError(f"robots.txt disallows {url}")
        backoff = 2.0
        last: Exception | None = None
        for _ in range(self.s.max_retries):
            async with self.sem:
                try:
                    r = await self.client.get(url)
                except httpx.HTTPError as exc:
                    last = exc
                    r = None
                await asyncio.sleep(self.delay)
            if r is not None:
                if r.status_code < 400:
                    return r
                if r.status_code in (404, 410):
                    return r  # gone: caller decides, no point retrying
                last = httpx.HTTPStatusError(str(r.status_code), request=r.request, response=r)
                if r.status_code in (429, 503):
                    wait = r.headers.get("Retry-After", "")
                    backoff = max(backoff, float(wait)) if wait.isdigit() else backoff
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 120)
        raise RuntimeError(f"giving up on {url}: {last}")

    async def sitemap_entries(self, sitemap_url: str, _depth: int = 0) -> list[SitemapEntry]:
        r = await self.get(sitemap_url)
        pages, children = parse_sitemap(r.text)
        if _depth < 3:
            for child in children:
                pages.extend(await self.sitemap_entries(child, _depth + 1))
        return pages

    async def aclose(self) -> None:
        await self.client.aclose()
