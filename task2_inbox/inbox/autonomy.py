"""When may the agent send on its own, and when does it lose that right?

Definitions (our choices, written down so they can be tested and argued with):

  "same kind"   = same (category, topic) pair. Topic is a short slug from the classifier,
                  e.g. (how_to, payment_gateway). Different topic = separate streak.
  "unchanged"   = the human's final text is >= 0.98 similar to the draft after ignoring
                  whitespace and case. A fixed typo still counts as a change on purpose:
                  we want the strictest reading before trusting the agent.
  Earn          = 20 unchanged drafts IN A ROW for that kind. Any edit resets the streak to 0.
  Never earn    = refunds, complaints, quotes, new projects, billing, follow-ups (HIGH_RISK).
                  Only how_to and account_access are eligible. Wrong auto-replies there are cheap.
  Per-email     = even when autonomous, the email is held for a human if the Brain was not
                  confident, did not answer, or the email looks like a prompt injection.
  Spot checks   = ~10% of autonomous drafts are held back for human review (audit).
                  If a spot check is edited at all, or rejected, autonomy is revoked at once
                  and the streak restarts. This is how the agent loses the freedom when quality drops.
"""
from __future__ import annotations

from .models import AUTONOMY_ELIGIBLE, Classification
from .store import Store

STREAK_NEEDED = 20
UNCHANGED_AT = 0.98
MIN_CONFIDENCE = 0.6


class Autonomy:
    def __init__(self, store: Store) -> None:
        self.store = store

    def decide(self, c: Classification, brain_answered: bool, confidence: float) -> str:
        """Returns 'auto' or 'human'."""
        if c.category not in AUTONOMY_ELIGIBLE or c.injection_suspected:
            return "human"
        if not brain_answered or confidence < MIN_CONFIDENCE:
            return "human"
        return "auto" if self.store.get_autonomy(c.category, c.topic)["state"] == "autonomous" else "human"

    def on_outcome(self, category: str, topic: str, similarity: float, was_audit: bool) -> None:
        if category not in AUTONOMY_ELIGIBLE:
            return
        row = self.store.get_autonomy(category, topic)
        unchanged = similarity >= UNCHANGED_AT
        if row["state"] == "autonomous":
            if was_audit and not unchanged:
                self.store.set_autonomy(category, topic, 0, "supervised", f"spot check failed (similarity {similarity:.2f})")
                self.store.log("autonomy_revoked", category=category, topic=topic, similarity=similarity)
            return
        if unchanged:
            streak = row["streak"] + 1
            if streak >= STREAK_NEEDED:
                self.store.set_autonomy(category, topic, streak, "autonomous")
                self.store.log("autonomy_granted", category=category, topic=topic)
            else:
                self.store.set_autonomy(category, topic, streak, "supervised")
        else:
            self.store.set_autonomy(category, topic, 0, "supervised", row["revoked_reason"])

    def revoke(self, category: str, topic: str, reason: str) -> None:
        """Manual kill switch (e.g. a customer complained about an auto-sent reply)."""
        self.store.set_autonomy(category, topic, 0, "supervised", reason)
        self.store.log("autonomy_revoked", category=category, topic=topic, reason=reason)
