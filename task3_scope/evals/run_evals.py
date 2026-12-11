"""Task 3 evals. 25 cases: 17 recall cases over two transcripts + 8 meeting-2 diff cases.

    GEMINI_API_KEY=... python evals/run_evals.py --llm gemini --model gemini-2.5-flash
    ANTHROPIC_API_KEY=... python evals/run_evals.py --llm claude --model claude-sonnet-5-5 --out sonnet.json

Also reports: share of requirements whose client quote is real (hallucination check),
tokens, seconds, and cost per full meeting-to-proposal run. BRAIN_URL is used for the product-fit step;
if the Brain is not running, fit becomes 'unknown' and the run still completes (that is itself a tested path).
A case passes when a keyword from its list appears in the title or detail of an extracted item.
That is a coarse check. Read the printed items yourself too.  --llm fake only tests plumbing.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scope.agents import Agents  # noqa: E402
from scope.brain_client import HttpBrain  # noqa: E402
from scope.llm import make_llm  # noqa: E402
from scope.pipeline import Config, Pipeline  # noqa: E402

PRICES = {"gemini": (0.0, 0.0), "haiku": (1.0, 5.0), "sonnet": (3.0, 15.0), "opus": (15.0, 75.0)}  # USD per 1M tokens; verify before publishing
USD_TO_INR = 85.0


def price_for(name: str) -> tuple[float, float]:
    for k, v in PRICES.items():
        if k in name:
            return v
    return (0.0, 0.0)


def hit(words: list[str], text: str) -> bool:
    t = text.lower()
    return any(w in t for w in words)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", default="fake")
    ap.add_argument("--model")
    ap.add_argument("--out")
    a = ap.parse_args()
    spec = json.loads((ROOT / "evals" / "cases.json").read_text())
    llm = make_llm(a.llm, a.model)
    brain = HttpBrain()
    pipe = Pipeline(Agents(llm, brain), brain, Config())
    t0 = time.time()

    results: list[dict] = []
    verified = total_items = 0
    packages = {}
    for key in ("meeting1_recall", "meeting3_recall"):
        block = spec[key]
        text = (ROOT / block["transcript"]).read_text()
        pkg = pipe.build(key, {key: text})
        packages[key] = pkg
        verified += sum(i.req.verified for i in pkg.items)
        total_items += len(pkg.items)
        blob = [(i.req.title + " " + i.req.detail) for i in pkg.items]
        for c in block["cases"]:
            ok = any(hit(c["any_of"], b) for b in blob)
            results.append({"id": c["id"], "passed": ok})
        print(f"\n{key}: extracted {len(pkg.items)} items, {pkg.total_hours()}h")
        for i in pkg.items:
            print(f"  {i.req.id} {i.req.title} | fit={i.fit.fit if i.fit else '-'} | {i.likely_hours}h | verified={i.req.verified}")

    # meeting 2: approve baseline, then apply the follow-up
    base = packages["meeting1_recall"]
    pipe.approve(base, "eval") if not any(f.severity == "blocker" for f in base.findings) else base.__setattr__("approval", "approved")
    _, report = pipe.update(base, "meeting2", (ROOT / spec["meeting2_diff"]["transcript"]).read_text())
    print("\nChange report:")
    for e in report.entries:
        print(f"  {e.kind:9} {e.title} ({e.hours_before}h -> {e.hours_after}h)")
    for c in spec["meeting2_diff"]["cases"]:
        kinds = {e.kind for e in report.entries if hit(c["title_any_of"], e.title)}
        results.append({"id": c["id"], "passed": bool(kinds & set(c["expect"])), "saw": sorted(kinds)})

    secs = time.time() - t0
    u = llm.usage
    pin, pout = price_for(llm.name)
    usd = (u.input_tokens * pin + u.output_tokens * pout) / 1e6
    passed = sum(r["passed"] for r in results)
    out = {
        "model": llm.name, "real_run": a.llm != "fake", "cases": len(results), "passed": passed,
        "pass_rate": round(passed / len(results), 3),
        "quote_verified_rate": round(verified / max(total_items, 1), 3),
        "seconds_total": round(secs, 1), "llm_calls": u.calls,
        "tokens_in": u.input_tokens, "tokens_out": u.output_tokens,
        "cost_inr_total": round(usd * USD_TO_INR, 2), "failed": [r for r in results if not r["passed"]],
    }
    print("\n" + json.dumps(out, indent=2))
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
