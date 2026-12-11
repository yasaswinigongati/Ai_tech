"""Orchestration: meetings in, a reviewed ScopePackage out. A human approves before anything is released.

Flow for the first meeting(s):
  parse -> chunk -> Extractor (per chunk) -> Consolidator -> verify quotes -> FitChecker (Brain)
  -> Clarifier -> Estimator -> Reviewer -> Writer -> status=draft  ... human approves ... -> released

Flow for a follow-up meeting:
  same extraction -> Matcher against the approved scope -> only changed/new items are re-estimated
  -> ChangeReport. Items that are new AFTER approval become status 'extra' and are quoted separately.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .agents import PROMPT_VERSIONS, Agents
from .brain_client import Brain
from .models import (ChangeEntry, ChangeReport, Quote, RawRequirement, Requirement, ReviewFinding, ScopeItem,
                     ScopePackage)
from .transcript import chunk_turns, parse_turns, quote_in_transcript, render

log = logging.getLogger("scope")
CONTINGENCY = 0.15


@dataclass
class Config:
    hourly_rate: float = 2500.0
    currency: str = "INR"
    chunk_chars: int = 6000


class ApprovalRequired(Exception):
    """Raised when something tries to leave the building before a human said yes."""


class Pipeline:
    def __init__(self, agents: Agents, brain: Brain, cfg: Config | None = None) -> None:
        self.a, self.brain, self.cfg = agents, brain, cfg or Config()

    # ---------- shared: transcript -> verified requirements ----------
    def _requirements(self, meeting: str, transcript: str, start_id: int) -> list[tuple[Requirement, str]]:
        turns = parse_turns(transcript)
        raws: list[RawRequirement] = []
        for chunk in chunk_turns(turns, self.cfg.chunk_chars):
            raws.extend(self.a.extract(render(chunk)))
        merged = self.a.consolidate(raws)
        out: list[tuple[Requirement, str]] = []
        for n, r in enumerate(merged, start=start_id):
            ok = bool(r.quote) and quote_in_transcript(r.quote, transcript)
            req = Requirement(
                id=f"R{n:02d}", title=r.title.strip(), detail=r.detail.strip(), priority=r.priority,
                evidence=[Quote(meeting=meeting, speaker=r.speaker, text=r.quote)] if ok else [],
                verified=ok, meeting=meeting,
            )
            out.append((req, r.stance))
        return out

    def _estimate_item(self, item: ScopeItem) -> None:
        item.tasks = self.a.estimate(item.req, item.fit)

    # ---------- first meeting(s) ----------
    def build(self, project: str, meetings: dict[str, str]) -> ScopePackage:
        items: list[ScopeItem] = []
        for name, text in meetings.items():
            for req, stance in self._requirements(name, text, len(items) + 1):
                if stance == "wants":
                    items.append(ScopeItem(req=req))
        for it in items:
            it.fit = self.a.fit(self.brain, it.req)
            self._estimate_item(it)
        pkg = ScopePackage(project=project, meetings=list(meetings), items=items,
                           prompt_versions=dict(PROMPT_VERSIONS))
        pkg.questions = self.a.clarify([i.req for i in items])
        self._finish(pkg)
        return pkg

    def _finish(self, pkg: ScopePackage) -> None:
        pkg.findings = self.review(pkg)
        pkg.proposal_md = self.a.write(pkg, self.cfg.hourly_rate, self.cfg.currency)
        pkg.approval, pkg.approved_by = "draft", ""   # any change sends it back to a human

    # ---------- review: cheap code checks first, one LLM pass after ----------
    def review(self, pkg: ScopePackage) -> list[ReviewFinding]:
        f: list[ReviewFinding] = []
        active = [i for i in pkg.items if i.status != "dropped"]
        if not active:
            f.append(ReviewFinding(severity="blocker", message="No requirements were found in the transcripts."))
        for i in active:
            if not i.req.verified:
                f.append(ReviewFinding(severity="blocker",
                         message=f"{i.req.id} '{i.req.title}': no matching quote found in the transcript. Confirm the client asked for this."))
            if not i.tasks:
                f.append(ReviewFinding(severity="blocker", message=f"{i.req.id} '{i.req.title}' has no estimate."))
            if i.fit and i.fit.fit == "unknown":
                f.append(ReviewFinding(severity="warning", message=f"{i.req.id}: could not check whether an existing setting covers this."))
            for t in i.tasks:
                if t.hours_high > 4 * max(t.hours_likely, 0.5):
                    f.append(ReviewFinding(severity="warning", message=f"{i.req.id} '{t.title}': high estimate is over 4x likely. Wide uncertainty."))
            if i.fit and i.fit.fit == "existing_feature" and i.likely_hours > 4:
                f.append(ReviewFinding(severity="warning", message=f"{i.req.id}: an existing feature covers this but {i.likely_hours}h is estimated."))
        try:
            f.extend(self.a.review_llm(pkg))
        except ValueError:
            f.append(ReviewFinding(severity="warning", message="Automated senior review could not run. Review by hand."))
        return f

    # ---------- human gate ----------
    def approve(self, pkg: ScopePackage, who: str) -> ScopePackage:
        blockers = [x for x in pkg.findings if x.severity == "blocker"]
        if blockers:
            raise ApprovalRequired(f"{len(blockers)} blocker(s) must be resolved first: {blockers[0].message}")
        if not who.strip():
            raise ApprovalRequired("approver name required")
        pkg.approval, pkg.approved_by = "approved", who.strip()
        return pkg

    def release(self, pkg: ScopePackage) -> str:
        """The only way to get client-facing text out. Refuses unless a human approved this exact version."""
        if pkg.approval != "approved":
            raise ApprovalRequired("Not approved by a human. Nothing is sent to the client.")
        return pkg.proposal_md

    def resolve_finding(self, pkg: ScopePackage, index: int, req_verified: bool = True) -> None:
        """Human says 'yes, the client really asked for that' for an unverified item."""
        msg = pkg.findings[index].message
        for i in pkg.items:
            if msg.startswith(i.req.id):
                i.req.verified = req_verified
        pkg.findings = self.review(pkg)

    # ---------- follow-up meeting ----------
    def update(self, baseline: ScopePackage, meeting_name: str, transcript: str) -> tuple[ScopePackage, ChangeReport]:
        """Apply a later meeting to an earlier scope. Re-estimates ONLY changed and new items."""
        was_approved = baseline.approval == "approved"
        new = self._requirements(meeting_name, transcript, len(baseline.items) + 1)
        reqs = [r for r, _ in new]
        stances = [s for _, s in new]
        matches = {m["index"]: m for m in self.a.match(baseline.items, reqs) if isinstance(m.get("index"), int)}
        by_id = {i.req.id: i for i in baseline.items}
        items = [i.model_copy(deep=True) for i in baseline.items]
        by_id_new = {i.req.id: i for i in items}
        entries: list[ChangeEntry] = []
        touched: set[str] = set()
        next_n = len(baseline.items) + 1

        for n, req in enumerate(reqs):
            m = matches.get(n, {})
            change = m.get("change", "new")
            target = by_id_new.get(m.get("match") or "")
            ev = req.evidence[0].text if req.evidence else ""
            if change == "dropped" or stances[n] == "drops":
                if target and target.status != "dropped":
                    touched.add(target.req.id)
                    entries.append(ChangeEntry(kind="dropped", req_id=target.req.id, title=target.req.title,
                                               hours_before=target.likely_hours, hours_after=0.0, evidence=ev))
                    target.status = "dropped"
                    target.note = f"Dropped in {meeting_name}"
            elif change == "changed" and target is not None:
                touched.add(target.req.id)
                before = target.likely_hours
                target.req.detail = f"{target.req.detail} UPDATE ({meeting_name}): {req.detail}"
                if ev:
                    target.req.evidence.append(req.evidence[0])
                target.fit = self.a.fit(self.brain, target.req)
                self._estimate_item(target)
                target.status = "changed"
                target.note = str(m.get("what_changed", ""))
                entries.append(ChangeEntry(kind="changed", req_id=target.req.id, title=target.req.title,
                                           detail=target.note, hours_before=before, hours_after=target.likely_hours, evidence=ev))
            elif change == "same" and target is not None:
                continue
            else:  # new
                req.id = f"R{next_n:02d}"
                next_n += 1
                it = ScopeItem(req=req, status="extra" if was_approved else "new",
                               note="Requested after the scope was approved. Quote separately." if was_approved else "")
                it.fit = self.a.fit(self.brain, req)
                self._estimate_item(it)
                items.append(it)
                entries.append(ChangeEntry(kind="extra" if was_approved else "new", req_id=req.id, title=req.title,
                                           detail=req.detail, hours_after=it.likely_hours, evidence=ev))
        for it in baseline.items:
            if it.req.id not in touched:
                entries.append(ChangeEntry(kind="unchanged", req_id=it.req.id, title=it.req.title,
                                           hours_before=it.likely_hours, hours_after=it.likely_hours))
        pkg = baseline.model_copy(deep=True)
        pkg.items, pkg.version = items, baseline.version + 1
        pkg.meetings = baseline.meetings + [meeting_name]
        pkg.questions = self.a.clarify([i.req for i in items if i.status in ("changed", "new", "extra")])
        self._finish(pkg)
        return pkg, ChangeReport(from_version=baseline.version, to_version=pkg.version, entries=entries)


def contingency_total(pkg: ScopePackage) -> float:
    return round(pkg.total_hours() * (1 + CONTINGENCY), 1)
