"""Command line: python -m brain.cli crawl | sync | ask "question" | stats"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging

from .config import get_settings
from .crawler import PoliteFetcher
from .db import Database
from .ingest import Ingestor
from .llm import Embedder, make_llm
from .qa import QA


def main() -> None:
    p = argparse.ArgumentParser(prog="brain")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("crawl", help="first full read (resumable)")
    c.add_argument("--limit", type=int, default=None, help="stop after N pages (good for a first test)")
    sub.add_parser("sync", help="daily diff: add/update/remove only what changed")
    a = sub.add_parser("ask")
    a.add_argument("question")
    sub.add_parser("stats")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    s = get_settings()
    db = Database(s.db_path)
    if args.cmd == "stats":
        print(json.dumps(db.stats(), indent=2))
        return
    llm, emb = make_llm(s), Embedder(s.embed_model)
    if args.cmd == "ask":
        print(json.dumps(QA(s, db, llm, emb).ask(args.question).as_dict(), indent=2))
        return

    async def run() -> None:
        fetcher = PoliteFetcher(s)
        ing = Ingestor(s, db, llm, emb, fetcher)
        try:
            rep = await (ing.initial_crawl(args.limit) if args.cmd == "crawl" else ing.daily_sync())
            print(json.dumps(rep.as_dict(), indent=2))
        finally:
            await fetcher.aclose()

    asyncio.run(run())


if __name__ == "__main__":
    main()
