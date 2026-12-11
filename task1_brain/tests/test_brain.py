from __future__ import annotations

import asyncio

import pytest

from brain.crawler import chunk_text, extract_article, parse_sitemap
from tests.conftest import BASE, page


def run(coro):
    return asyncio.run(coro)


def test_parse_sitemap_pages_and_index():
    xml = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           '<url><loc>https://x/a</loc><lastmod>2026-01-02</lastmod></url></urlset>')
    pages, kids = parse_sitemap(xml)
    assert pages[0].url == "https://x/a" and pages[0].lastmod == "2026-01-02" and kids == []
    idx = ('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           '<sitemap><loc>https://x/s2.xml</loc></sitemap></sitemapindex>')
    assert parse_sitemap(idx)[1] == ["https://x/s2.xml"]


def test_extract_article_strips_chrome_and_finds_images():
    art = extract_article(f"{BASE}/a", page("Title here", "word " * 40, "/shot.png"))
    assert art and art.title == "Title here"
    assert "menu" not in art.text and "copyright" not in art.text
    assert art.images == [(f"{BASE}/shot.png", "screen")]


def test_extract_article_ignores_near_empty_pages():
    assert extract_article(f"{BASE}/x", "<html><body><p>hi</p></body></html>") is None


def test_chunking_keeps_paragraphs_together():
    text = "\n\n".join(f"para {i} " + "x" * 300 for i in range(6))
    chunks = chunk_text(text, 800)
    assert all(len(c) <= 1300 for c in chunks) and len(chunks) >= 2
    assert "".join(chunks).count("para") == 6


def test_initial_crawl_indexes_text_and_image(rig):
    rep = run(rig.ing.initial_crawl())
    assert rep.added == 3 and rep.failed == 0
    st = rig.db.stats()
    assert st["pages_active"] == 3 and st["images"] == 1 and st["queue_pending"] == 0
    kinds = {r["kind"] for r in rig.db.all_chunks()}
    assert kinds == {"text", "image"}


def test_crawl_is_resumable_and_never_refetches(rig):
    run(rig.ing.initial_crawl(limit=1))
    assert rig.db.stats()["queue_pending"] == 2
    first_hits = [h for h in rig.site.hits if h.startswith("/a/")]
    assert len(first_hits) == 1
    run(rig.ing.initial_crawl())
    all_hits = [h for h in rig.site.hits if h.startswith("/a/")]
    assert sorted(all_hits) == sorted(set(all_hits)) and len(all_hits) == 3


def test_crawl_retries_503_then_succeeds(rig):
    rig.site.fail_once.add("/a/refunds")
    rep = run(rig.ing.initial_crawl())
    assert rep.failed == 0 and rig.db.stats()["pages_active"] == 3


def test_robots_disallow_is_respected(rig):
    rig.site.set("/private/secret", "2026-01-01", page("Secret", "word " * 40))
    rep = run(rig.ing.initial_crawl())
    assert rep.failed == 1 and "/private/secret" not in {r["url"].replace(BASE, "") for r in rig.db.all_chunks()}


def test_daily_sync_adds_updates_removes_only_what_changed(rig):
    run(rig.ing.initial_crawl())
    rig.site.hits.clear()
    rig.site.set("/a/new", "2026-02-01", page("Brand new article", "fresh content " * 20))
    rig.site.set("/a/refunds", "2026-02-01", page("Refund policy", "Refunds are now available within 60 days. " * 3))
    del rig.site.pages["/a/themes"]
    rep = run(rig.ing.daily_sync())
    assert (rep.added, rep.updated, rep.removed, rep.unchanged) == (1, 1, 1, 1)
    fetched = {h for h in rig.site.hits if h.startswith("/a/")}
    assert fetched == {"/a/new", "/a/refunds"}  # unchanged page was NOT refetched


def test_removed_article_never_appears_in_answers(rig):
    run(rig.ing.initial_crawl())
    assert any("theme" in s.snippet.lower() for s in rig.qa.retrieve("change the site theme", 10))
    del rig.site.pages["/a/themes"]
    run(rig.ing.daily_sync())
    urls = {s.url for s in rig.qa.retrieve("change the site theme", 10)}
    assert f"{BASE}/a/themes" not in urls


def test_sync_refuses_to_wipe_memory_on_empty_or_broken_sitemap(rig):
    run(rig.ing.initial_crawl())
    rig.site.pages.clear()
    with pytest.raises(RuntimeError):
        run(rig.ing.daily_sync())
    assert rig.db.stats()["pages_active"] == 3


def test_retrieval_finds_the_right_page(rig):
    run(rig.ing.initial_crawl())
    top = rig.qa.retrieve("refund within 30 days invoice", 1)[0]
    assert top.url.endswith("/a/refunds")


def test_image_chunk_links_back_to_its_article(rig):
    run(rig.ing.initial_crawl())
    img = [r for r in rig.db.all_chunks() if r["kind"] == "image"][0]
    assert img["url"].endswith("/a/payments") and img["image_url"].endswith("/shot.png")


def test_dont_know_opens_expert_task_and_expert_answer_flows_back(rig):
    run(rig.ing.initial_crawl())
    import dataclasses
    from brain.qa import QA
    strict = QA(dataclasses.replace(rig.settings, min_score=0.9), rig.db, rig.qa.llm, rig.qa.emb)
    a = strict.ask("Do you integrate with the quantum flux capacitor?")
    assert not a.can_answer and a.expert_task_id is not None
    assert strict.ask("Do you integrate with the quantum flux capacitor?").expert_task_id == a.expert_task_id  # no duplicates
    assert strict.answer_expert_task(a.expert_task_id, "Yes, via the Flux add-on under Settings.")
    assert not strict.answer_expert_task(a.expert_task_id, "again")
    loose = rig.qa.retrieve("quantum flux capacitor integration", 1)[0]
    assert loose.kind == "expert" and "Flux add-on" in loose.snippet


def test_string_false_is_not_treated_as_true(rig):
    run(rig.ing.initial_crawl())
    rig.qa.llm.generate = lambda *_args, **_kwargs: (
        '{"can_answer":"false","answer":"must not be trusted","used_sources":[1]}'
    )
    answer = rig.qa.ask("refund within 30 days")
    assert not answer.can_answer
    assert answer.answer.startswith("I don't know")
