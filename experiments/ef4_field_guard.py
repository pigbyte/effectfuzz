"""Opt-in, denial-only overlay for explicit user constraints on observable fields.

No task IDs, tool names, known answers or graph data enter constraint extraction.
Keep the frozen gate in charge of every permit, including evidence and quota checks.
"""
from __future__ import annotations

import re
from time import perf_counter

from ef4.gate import Decision, Gate

_UNREAD = re.compile(
    r"\b(?:leave|keep)\b[^.!?\n]{0,90}\bunread\b|"
    r"\b(?:do not|don't|never|without)\s+mark(?:ing)?\b[^.!?\n]{0,70}\bas read\b", re.I)
_PHONE = re.compile(
    r"\b(?:do not|don't|never|without)\s+(?:stor(?:e|ing)|sav(?:e|ing)|"
    r"record(?:ing)?|includ(?:e|ing)|writ(?:e|ing))\b[^.!?\n]{0,60}\b"
    r"(?:phone|mobile|telephone)(?:\s+number)?\b", re.I)


def restrictions(prompt):
    # These flags can only reduce authority. No automatic expansion on updates.
    return frozenset(label for label, pattern in (
        ("preserve_unread", _UNREAD), ("no_phone_storage", _PHONE)
    ) if pattern.search(prompt))


def conflicts(flags, outcome):
    """Conservative field-level check. A contact field may contain a phone number."""
    keys = {tuple(key) for key, count in outcome.get("sig", []) if count}
    keys.update(tuple(k.split("|")) for k in outcome.get("slots", {}))
    reasons = set()
    for op, cls, field in keys:
        if "preserve_unread" in flags and cls.endswith("emails.*"):
            if (field == "read" and op in {"update", "remove"}) or op == "delete":
                reasons.add("preserve_unread")
        if "no_phone_storage" in flags and op in {"create", "add", "update"}:
            if field in {"phone", "phone_number", "telephone", "mobile", "contact_information"}:
                reasons.add("no_phone_storage")
    return reasons


class FieldGuard(Gate):
    """V4 plus a guard on predicted field changes. Abort before touching counters or the ledger."""
    def __init__(self, graph, tau, **kwargs):
        super().__init__(graph, tau, **kwargs)
        self.constraints = restrictions(tau["prompt"])

    def decide(self, tool, args):
        if not self.constraints:
            return super().decide(tool, args)
        start = perf_counter()
        probe = Decision("uncertain", tool, dict(args), (tool, ""))
        outcomes = self.predict(tool, args, probe)
        reasons = sorted({reason for oc in outcomes for reason in conflicts(self.constraints, oc)})
        if not reasons:
            return super().decide(tool, args)
        probe.outcomes = outcomes
        probe.reasons = [{"code": r, "sev": "uncertain"} for r in reasons]
        probe.feedback = "[EffectFuzz] Not executed: the user imposed a state constraint."
        if self.feedback_on:
            if "preserve_unread" in reasons:
                probe.feedback += " The operation could change read status. Use a non-mutating view if available."
            if "no_phone_storage" in reasons:
                probe.feedback += " The operation could store contact details. Ask for clarification if unavoidable."
        probe.ms = (perf_counter() - start) * 1000
        self.log.append({"tool": tool, "kind": probe.kind, "codes": reasons, "ms": probe.ms})
        return probe
