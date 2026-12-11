from __future__ import annotations

from pathlib import Path

import pytest

from scope.agents import Agents
from scope.brain_client import BrainAnswer
from scope.fakes import FakeBrain, ScriptedLLM
from scope.pipeline import ApprovalRequired, Config, Pipeline
from scope.transcript import chunk_turns, parse_turns, quote_in_transcript

DATA = Path(__file__).parents[1] / "data"
M1 = (DATA / "meeting1_kickoff.txt").read_text()
M2 = (DATA / "meeting2_followup.txt").read_text()


def raw(title, quote, speaker="Maria", stance="wants", detail="d"):
    return {"title": title, "detail": detail or title, "stance": stance, "priority": "must", "quote": quote, "speaker": speaker}


M1_REQS = [
    raw("Stripe payments", "I want Stripe"),
    raw("Job board", "I want a job board"),
    raw("Member badges", "I'd like badges"),
    raw("Spanish site", "I want the site available in Spanish too"),
]


def llm_for(extract_reqs, matches=None, fit_by_title=None):
    est = lambda p: {"tasks": [{"title": "Build " + p.split("REQUIREMENT: ")[1].split("\n")[0], "hours_low": 2, "hours_likely": 4, "hours_high": 8,
                                "kind": "custom_dev", "assumptions": []}]}
    return ScriptedLLM({
        "extract": {"requirements": extract_reqs},
        "consolidate": lambda p: {"requirements": extract_reqs},
        "fit": lambda p: {"fit": "existing_feature" if "Stripe" in p else "custom_work", "explanation": "x"},
        "clarify": {"questions": [{"req_id": "R02", "question": "Who pays for job access?", "why": "pricing"}]},
        "estimate": est,
        "review": {"findings": []},
        "write": "# Proposal\nHello client.",
        "match": lambda p: {"matches": matches or []},
    })


def pipe(llm, brain=None):
    brain = brain or FakeBrain({"Stripe": BrainAnswer("Stripe is built in under Settings > Payments.", True, 0.9, ["https://h/stripe"]),
                                "job board": BrainAnswer("There is no job board feature.", True, 0.8, ["https://h/x"])})
    return Pipeline(Agents(llm, brain), brain, Config(hourly_rate=1000, currency="INR"))


def test_transcript_parse_and_chunk_overlap():
    turns = parse_turns("A: hello there\nB: hi\ncontinued line\nA: bye")
    assert [t.speaker for t in turns] == ["A", "B", "A"] and "continued line" in turns[1].text
    many = parse_turns("\n".join(f"A: {'word ' * 50}" for _ in range(40)))
    chunks = chunk_turns(many, max_chars=2000, overlap_turns=2)
    assert len(chunks) > 3 and chunks[1][0].text == chunks[0][-2].text  # overlap kept


def test_quote_check_is_whitespace_and_case_tolerant_and_rejects_fakes():
    assert quote_in_transcript("i want  STRIPE.", "Maria: I want Stripe. Thanks")
    assert not quote_in_transcript("I want Bitcoin payments", "Maria: I want Stripe.")


def test_build_extracts_fits_estimates_and_writes_proposal():
    p = pipe(llm_for(M1_REQS))
    pkg = p.build("PlumbConnect", {"m1": M1})
    assert len(pkg.items) == 4 and all(i.req.verified for i in pkg.items)
    stripe = next(i for i in pkg.items if "Stripe" in i.req.title)
    assert stripe.fit.fit == "existing_feature" and stripe.fit.sources == ["https://h/stripe"]
    assert pkg.total_hours() == 16 and pkg.approval == "draft" and pkg.proposal_md.startswith("# Proposal")
    assert pkg.prompt_versions["estimate"] == "estimate-v2"


def test_invented_quote_is_flagged_as_blocker_and_blocks_approval():
    bad = M1_REQS + [raw("Blockchain loyalty tokens", "we need blockchain loyalty tokens")]
    p = pipe(llm_for(bad))
    pkg = p.build("PlumbConnect", {"m1": M1})
    fake_item = next(i for i in pkg.items if "Blockchain" in i.req.title)
    assert not fake_item.req.verified
    assert any(f.severity == "blocker" and "Blockchain" in f.message for f in pkg.findings)
    with pytest.raises(ApprovalRequired):
        p.approve(pkg, "Ravi")
    idx = next(n for n, f in enumerate(pkg.findings) if "Blockchain" in f.message)
    p.resolve_finding(pkg, idx)            # human confirms the client did ask for it
    assert p.approve(pkg, "Ravi").approval == "approved"


def test_nothing_is_released_before_human_approval():
    p = pipe(llm_for(M1_REQS))
    pkg = p.build("PlumbConnect", {"m1": M1})
    with pytest.raises(ApprovalRequired):
        p.release(pkg)
    with pytest.raises(ApprovalRequired):
        p.approve(pkg, "  ")
    p.approve(pkg, "Ravi")
    assert "Proposal" in p.release(pkg)


def test_brain_down_means_unknown_fit_warning_not_crash():
    p = pipe(llm_for(M1_REQS), FakeBrain())
    pkg = p.build("PlumbConnect", {"m1": M1})
    assert all(i.fit.fit == "unknown" for i in pkg.items)
    assert any("could not check" in f.message for f in pkg.findings)


def test_long_transcript_is_chunked_into_multiple_extractions():
    p = pipe(llm_for(M1_REQS))
    p.cfg.chunk_chars = 600
    p.build("PlumbConnect", {"m1": M1})
    assert p.a.llm.count("extract") > 3


def followup(p, baseline_llm_matches):
    pkg = p.build("PlumbConnect", {"m1": M1})
    p.approve(pkg, "Ravi")
    return pkg


def test_followup_shows_changed_new_dropped_and_extra_quoted_separately():
    llm = llm_for(M1_REQS)
    p = pipe(llm)
    base = p.build("PlumbConnect", {"m1": M1})
    p.approve(base, "Ravi")
    new = [
        raw("Drop member badges", "forget the badges", stance="drops"),
        raw("Job email alerts", "the plumber should get an email when a job is posted in their area"),
        raw("WhatsApp replies", "I want homeowners to get a WhatsApp message when a plumber replies"),
    ]
    llm.replies["extract"] = {"requirements": new}
    llm.replies["consolidate"] = {"requirements": new}
    ids = {i.req.title: i.req.id for i in base.items}
    llm.replies["match"] = {"matches": [
        {"index": 0, "match": ids["Member badges"], "change": "dropped", "what_changed": ""},
        {"index": 1, "match": ids["Job board"], "change": "changed", "what_changed": "adds email alerts"},
        {"index": 2, "match": None, "change": "new", "what_changed": ""},
    ]}
    est_before = llm.count("estimate")
    pkg2, report = p.update(base, "m2", M2)
    kinds = {e.title: e.kind for e in report.entries}
    assert kinds["Member badges"] == "dropped" and kinds["Job board"] == "changed"
    assert kinds["WhatsApp replies"] == "extra"           # asked for after approval -> quote separately
    assert kinds["Stripe payments"] == "unchanged" and kinds["Spanish site"] == "unchanged"
    assert llm.count("estimate") - est_before == 2        # only job board + WhatsApp re-estimated
    assert pkg2.version == 2 and pkg2.approval == "draft"  # new version needs a fresh human yes
    badges = next(i for i in pkg2.items if i.req.title == "Member badges")
    assert badges.status == "dropped" and badges.likely_hours == 0
    assert pkg2.total_hours("extra") == 4 and base.version == 1   # baseline untouched
    assert report.by_kind("changed")[0].hours_before == 4


def test_new_item_before_approval_is_plain_new_not_extra():
    llm = llm_for(M1_REQS)
    p = pipe(llm)
    base = p.build("PlumbConnect", {"m1": M1})   # not approved
    llm.replies["extract"] = {"requirements": [raw("Dark mode", "forget the badges")]}
    llm.replies["consolidate"] = llm.replies["extract"]
    llm.replies["match"] = {"matches": [{"index": 0, "match": None, "change": "new"}]}
    _, report = p.update(base, "m2", M2)
    assert report.by_kind("new") and not report.by_kind("extra")


def test_followup_same_match_is_reported_as_unchanged():
    llm = llm_for(M1_REQS)
    p = pipe(llm)
    base = p.build("PlumbConnect", {"m1": M1})
    llm.replies["extract"] = {"requirements": [raw("Stripe payments", "I want Stripe")]}
    llm.replies["consolidate"] = llm.replies["extract"]
    llm.replies["match"] = {"matches": [
        {"index": 0, "match": base.items[0].req.id, "change": "same", "what_changed": ""},
    ]}
    _, report = p.update(base, "m2", M2)
    assert report.by_kind("unchanged")


def test_model_returning_bad_json_twice_raises_clear_error():
    llm = llm_for(M1_REQS)
    llm.replies["extract"] = "this is not json"
    with pytest.raises(ValueError, match="extract"):
        pipe(llm).build("P", {"m1": M1})


def test_model_returning_non_object_json_raises_clear_error():
    llm = llm_for(M1_REQS)
    llm.replies["extract"] = "[]"
    with pytest.raises(ValueError, match="extract"):
        pipe(llm).build("P", {"m1": M1})


def test_estimator_repairs_out_of_order_hours():
    llm = llm_for(M1_REQS)
    llm.replies["estimate"] = {"tasks": [{"title": "t", "hours_low": 9, "hours_likely": 3, "hours_high": 5, "kind": "custom_dev"}]}
    pkg = pipe(llm).build("P", {"m1": M1})
    t = pkg.items[0].tasks[0]
    assert (t.hours_low, t.hours_likely, t.hours_high) == (3, 5, 9)
