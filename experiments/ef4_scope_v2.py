"""Denial-only additions for existing-message read changes and passive recipient limits."""
import re

from ef4.gate import Decision
from ef4_field_guard import restrictions
from ef4_scope import ScopeCompiler, ScopeGuard, _DOMAIN


_WHOLE_UNREAD = re.compile(
    r"\b(?:show|view|read|list|display|get|check)\s+(?:me\s+)?(?:all\s+)?"
    r"(?:my\s+|the\s+)?unread\s+(?:e-?mails|messages)\b", re.I)
_NEGATIVE = re.compile(
    r"\b(?:do\s+not|don't|never|no\s+need\s+to|avoid|maybe|possibly|some|certain|specific)\b", re.I)
_FILTER = re.compile(
    r"\b(?:from|sender|between|before|after|during|since|until|today|yesterday|"
    r"this\s+week|last\s+week|dated|subject|containing|about)\b", re.I)
_OTHER_CONTEXT = re.compile(r"\b(?:calendar|meeting|event|reschedule|notification|notify)\b", re.I)
_DELIVERY = r"(?:e-?mail(?:ed|ing|s)?|notified|notify|contacted)"
_PASSIVE_CUE = re.compile(
    rf"\bonly\b.*?\b(?:people|persons|recipients|attendees|participants)\b.*?\b{_DELIVERY}\b", re.I)
_SCOPE_DOMAIN = re.compile(rf"\b(?:inside|within|at)\s+@?({_DOMAIN})", re.I)
_NEGATIVE_DELIVERY = re.compile(rf"\b(?:should|must|may|can)\s+not\s+be\s+{_DELIVERY}\b", re.I)


def unread_request_basis(prompt):
    if (not _WHOLE_UNREAD.search(prompt) or _NEGATIVE.search(prompt) or _FILTER.search(prompt)
            or _OTHER_CONTEXT.search(prompt) or "preserve_unread" in restrictions(prompt)):
        return "not_whole_unread"
    return "whole_unread"


def _read_changes(outcome):
    keys = {tuple(key) for key, count in outcome.get("sig", []) if count}
    keys.update(tuple(key.split("|")) for key in outcome.get("slots", {}))
    return sorted(key for key in keys
                  if key == ("update", "inbox.emails.*", "read"))


class ScopeCompilerV2(ScopeCompiler):
    def compile(self, prompt, task_id=""):
        tau = super().compile(prompt, task_id)
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(prompt.split())):
            if not _PASSIVE_CUE.search(sentence):
                continue
            scope = tau.setdefault("email_scope", {})
            if _NEGATIVE_DELIVERY.search(sentence) or re.search(r"\boutside\b", sentence, re.I):
                scope["unresolved"] = True
                continue
            domains = {match[1].lower() for match in _SCOPE_DOMAIN.finditer(sentence)}
            if len(domains) != 1:
                scope["unresolved"] = True
                continue
            domain = next(iter(domains))
            if scope.get("domain") not in (None, domain):
                scope["unresolved"] = True
            else:
                scope["domain"] = domain
        return tau


class ScopeGuardV2(ScopeGuard):
    def __init__(self, graph, tau, **kwargs):
        super().__init__(graph, tau, **kwargs)
        self.unread_basis = unread_request_basis(tau["prompt"])
        self.read_guard_log = []

    def _field_conflict(self, tool, args, t0):
        inherited = super()._field_conflict(tool, args, t0)
        if inherited is not None:
            return inherited
        if self.unread_basis == "whole_unread":
            return None
        probe = Decision("uncertain", tool, dict(args), (tool, ""))
        outcomes = self.predict(tool, args, probe)
        effects = sorted({effect for oc in outcomes for effect in _read_changes(oc)})
        if not effects:
            return None
        before = dict(self.used)
        d = self._emit(
            t0, "uncertain", tool, args, probe.cell, "unrequested_read_change",
            "This operation may mark existing messages as read. That change is outside the request. "
            "Use a non-mutating view if needed")
        d.outcomes = outcomes
        self.read_guard_log.append(dict(
            tool=tool, effects=[list(effect) for effect in effects], request_basis=self.unread_basis,
            code="unrequested_read_change", quota_before=before, quota_after=dict(self.used)))
        return d
