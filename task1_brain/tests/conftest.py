"""A tiny fake help center served through httpx.MockTransport, so tests need no network."""
from __future__ import annotations

import dataclasses

import httpx
import pytest

from brain.config import Settings
from brain.crawler import PoliteFetcher
from brain.db import Database
from brain.ingest import Ingestor
from brain.llm import Embedder, FakeLLM
from brain.qa import QA

BASE = "https://help.example.com"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a49444154789c6300010000050001") + b"x"


def page(title: str, body: str, img: str | None = None) -> str:
    image = f'<img src="{img}" alt="screen">' if img else ""
    return (f"<html><body><nav>menu</nav><article><h1>{title}</h1><p>{body}</p>{image}</article>"
            f"<footer>copyright</footer></body></html>")


class FakeSite:
    def __init__(self) -> None:
        self.pages: dict[str, tuple[str, str]] = {}  # path -> (lastmod, html)
        self.hits: list[str] = []
        self.fail_once: set[str] = set()

    def set(self, path: str, lastmod: str, html: str) -> None:
        self.pages[path] = (lastmod, html)

    def sitemap(self) -> str:
        items = "".join(f"<url><loc>{BASE}{p}</loc><lastmod>{m}</lastmod></url>" for p, (m, _) in self.pages.items())
        return f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{items}</urlset>'

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.hits.append(path)
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        if path == "/sitemap.xml":
            return httpx.Response(200, text=self.sitemap())
        if path == "/shot.png":
            return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
        if path in self.fail_once:
            self.fail_once.discard(path)
            return httpx.Response(503, headers={"Retry-After": "0"})
        if path in self.pages:
            return httpx.Response(200, text=self.pages[path][1], headers={"content-type": "text/html"})
        return httpx.Response(404)


@pytest.fixture
def site() -> FakeSite:
    s = FakeSite()
    s.set("/a/payments", "2026-01-01", page(
        "Change your payment gateway",
        "Open Admin, go to Settings, then Payment Gateways. Choose Stripe and paste your secret key. "
        "Click Save. Test mode must be off before real customers can pay.", "/shot.png"))
    s.set("/a/refunds", "2026-01-01", page(
        "Refund policy",
        "Refunds are available within 30 days of purchase for annual plans. "
        "Contact support with your invoice number and the reason for the refund request."))
    s.set("/a/themes", "2026-01-01", page(
        "Change the site theme",
        "Go to Design, then Themes. Pick a theme and press Activate. Your menu and colours stay the same."))
    return s


@pytest.fixture
def settings(tmp_path) -> Settings:
    return dataclasses.replace(
        Settings(), sitemap_url=f"{BASE}/sitemap.xml", db_path=str(tmp_path / "t.sqlite3"),
        crawl_delay_s=0.0, max_retries=3, llm_provider="fake", min_score=0.0,
    )


@pytest.fixture
def rig(site, settings):
    db = Database(settings.db_path)
    llm, emb = FakeLLM(), Embedder("unused", force_hash=True)
    fetcher = PoliteFetcher(settings, httpx.AsyncClient(transport=httpx.MockTransport(site.handler), follow_redirects=True))
    fetcher.delay = 0.0
    ing = Ingestor(settings, db, llm, emb, fetcher)
    qa = QA(settings, db, llm, emb)
    return dataclasses.make_dataclass("Rig", ["site", "db", "ing", "qa", "fetcher", "settings"])(
        site, db, ing, qa, fetcher, settings)
