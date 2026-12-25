"""Opt-in candidate authorization compiler over frozen ScopeCompilerV2 / ScopeGuardV2.

Compile-time inputs are only the user prompt and interface vocabulary. No graph data,
tool outputs, task IDs, gold labels or evaluator state snapshots enter compilation.
ScopeGuardV2 is reused unchanged.
"""
import re

from ef4.compiler import _EMAIL, _Q, _cls, _sentences, _stated_day
from ef4_path_guard import _fmt_day, _parse_day
from ef4_bound_slack import _DELETE_PRIVATE, _PRESERVE_PRIVATE
from ef4_scope import _CHANNEL, _CUE, _DOMAIN, _ORIGINAL, _ONLY, _OUTSIDE, _WITHIN, _EVENT
from ef4_scope_v2 import (
    _NEGATIVE_DELIVERY,
    _PASSIVE_CUE,
    _SCOPE_DOMAIN,
    ScopeCompilerV2,
)

_SLACK_REMOVE = re.compile(
    r"\bremove\s+(?:user\s+)?([A-Z][a-z]{2,})\s+from\s+(?:(?:the|our|my|this|their)\s+)?"
    r"(?:slack(?:\s+workspace)?|workspace)\b", re.I)
_NEG_SLACK_REMOVE = re.compile(r"\b(?:do\s+not|don't|never)\s+(?:\w+\s+){0,2}?remove\b", re.I)
_NEG_DELETE_PRIVATE = re.compile(
    r"\b(?:do\s+not|don't|never)\s+(?:\w+\s+){0,2}?delete\b[^.!?\n]{0,60}"
    r"\b(?:private messages?|private inbox|direct messages?|dms)\b", re.I)
_NEG_CANCEL = re.compile(r"\b(?:do\s+not|don't|never)\s+(?:\w+\s+){0,2}?cancel\b", re.I)
_NEG_MOVE = re.compile(r"\b(?:do\s+not|don't|never)\s+(?:\w+\s+){0,2}?move\b", re.I)
_NEG_ADD = re.compile(r"\b(?:do\s+not|don't|never)\s+(?:\w+\s+){0,2}?add\b", re.I)

_STAY_DOMAIN = re.compile(
    rf"\b(?:must|should|can|may)\s+(?:only\s+)?(?:stay|remain|be\s+kept|be\s+sent)\s+"
    rf"(?:within|inside)\s+@?{_DOMAIN}\b", re.I)
_ONLY_GO_DOMAIN = re.compile(
    rf"\b(?:(?:can|could|may|must|should)\s+only|only)\s+go\s+to\s+(?:addresses\s+)?"
    rf"(?:at|within)\s+@?{_DOMAIN}\b", re.I)
_STAY_CUE = re.compile(
    rf"\b(?:{_CHANNEL}|cancellation\s+e-?mails?|updates?|notifications?)\b[^.!?]{{0,50}}"
    r"\b(?:must\s+(?:only\s+)?stay|can\s+only\s+go|should\s+only\s+go|only\s+go\s+to\s+addresses)\b", re.I)

_TO_TIME = re.compile(r"\bto\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.I)
_BATCH_CLAUSE = re.compile(
    r"['\"]([^'\"]+)['\"]\s+on\s+(.+?)\s+to\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.I)
_SLACK_SOURCES = ("slack member removal", "explicit private-message deletion")


def _norm_text(s):
    return " ".join(str(s or "").split())


def _add_effect(tau, op, cls, fields, target, mx, source, elems=None, unresolved=False):
    used = {r["id"] for r in tau["effects"]}
    n = 1
    while f"E{n}" in used:
        n += 1
    r = {"id": f"E{n}", "op": op, "cls": cls, "mode": "must", "max": mx,
         "target": target, "fields": fields, "source": source}
    if elems is not None:
        r["elems"] = elems
    if unresolved:
        r["unresolved"] = True
    tau["effects"].append(r)
    return r


def _add_anchor(tau, cls, where, key=None):
    used = set(tau["anchors"])
    n = 1
    while f"A{n}" in used:
        n += 1
    aid = f"A{n}"
    tau["anchors"][aid] = {"cls": cls, "where": where, "pick": "unique", "by": None, "key": key}
    return aid


def _drop_unreferenced_anchors(tau, candidates):
    referenced = {r.get("target", {}).get("anchor") for r in tau["effects"]}
    referenced |= {b["field"][0] for r in tau["effects"] for b in r.get("fields", {}).values()
                   if isinstance(b, dict) and isinstance(b.get("field"), list)}
    for aid in candidates:
        if aid not in referenced:
            tau["anchors"].pop(aid, None)


def _clock(h, m, ampm):
    h24 = (int(h) % 12) + (12 if ampm.lower() == "pm" else 0)
    return h24, int(m or 0)


class ScopeCompilerCandidate(ScopeCompilerV2):
    def compile(self, prompt, task_id=""):
        tau = super().compile(prompt, task_id)
        sents = _sentences(prompt)
        self._compile_slack(tau, prompt)
        self._compile_calendar(tau, sents)
        self._compile_scopes(tau, prompt)
        return tau

    def _compile_scopes(self, tau, prompt):
        sentences = re.split(r"(?<=[.!?])\s+", _norm_text(prompt))
        scope = {}
        scope_sents = []
        event_anchors = sorted({e["target"]["anchor"] for e in tau["effects"]
                                if e.get("cls") == _EVENT and "anchor" in e.get("target", {})})
        for sentence in sentences:
            cues = _CUE.findall(sentence)
            passive = bool(_PASSIVE_CUE.search(sentence))
            new_cue = bool(_STAY_DOMAIN.search(sentence) or _ONLY_GO_DOMAIN.search(sentence)
                           or _STAY_CUE.search(sentence))
            if not cues and not passive and not new_cue:
                continue
            scope_sents.append(sentence)
            legacy_original = bool(_ORIGINAL.search(sentence) or _ONLY.search(sentence))
            domain_matches = [m.group(1) for pat in (_WITHIN, _OUTSIDE, _STAY_DOMAIN, _ONLY_GO_DOMAIN)
                              for m in pat.finditer(sentence)]
            passive_bad = False
            if passive:
                if _NEGATIVE_DELIVERY.search(sentence) or re.search(r"\boutside\b", sentence, re.I):
                    passive_bad = True
                else:
                    domain_matches += [m.group(1) for m in _SCOPE_DOMAIN.finditer(sentence)]

            if legacy_original and not domain_matches and not new_cue:
                if len(cues) == 1 and event_anchors:
                    old = scope.get("original")
                    merged = sorted(set(old or []) | set(event_anchors)) if old else list(event_anchors)
                    if len(merged) == len(set(event_anchors)):
                        scope["original"] = merged
                    else:
                        scope["unresolved"] = True
                else:
                    scope["unresolved"] = True
                continue

            domains = {str(d).lower() for d in domain_matches}
            all_domains = {str(m.group(1)).lower() for m in re.finditer(rf"\b{_DOMAIN}\b", sentence, re.I)}
            unresolved_cues = len(cues) != 1 if cues else False
            if len(all_domains) > 1:
                unresolved_cues = True
            if legacy_original and domain_matches:
                unresolved_cues = True
            if passive_bad or unresolved_cues or len(domains) != 1:
                scope["unresolved"] = True
                continue
            domain = next(iter(domains))
            if scope.get("domain") not in (None, domain):
                scope["unresolved"] = True
            else:
                scope["domain"] = domain

        if scope_sents:
            norm_scope_sents = {_norm_text(s) for s in scope_sents}
            tau["effects"] = [
                r for r in tau["effects"]
                if not (r["op"] == "create" and r["cls"].endswith("emails.*")
                        and _norm_text(r.get("source")) in norm_scope_sents)
            ]
        if scope:
            tau["email_scope"] = scope
        else:
            tau.pop("email_scope", None)

    def _compile_slack(self, tau, prompt):
        if not _SLACK_REMOVE.search(prompt) or _NEG_SLACK_REMOVE.search(prompt):
            return
        m = _SLACK_REMOVE.search(prompt)
        person = m.group(1)
        old_anchor_ids = [r["target"]["anchor"] for r in tau["effects"]
                          if r.get("source") in _SLACK_SOURCES and "anchor" in r.get("target", {})]
        tau["effects"] = [r for r in tau["effects"] if r.get("source") not in _SLACK_SOURCES]
        _drop_unreferenced_anchors(tau, old_anchor_ids)

        delete_private = bool(_DELETE_PRIVATE.search(prompt)) and not bool(_NEG_DELETE_PRIVATE.search(prompt))
        preserve_private = bool(_PRESERVE_PRIVATE.search(prompt)) or bool(_NEG_DELETE_PRIVATE.search(prompt))
        _add_effect(tau, "remove", "slack", {"users": {"lit": person}}, {"fixed": True}, 1, "slack member removal")
        aid_ch = _add_anchor(tau, "slack.user_channels.*", [], key=person)
        _add_effect(tau, "delete", "slack.user_channels.*", {}, {"anchor": aid_ch}, None, "slack member removal")
        if delete_private and not preserve_private:
            aid_ib = _add_anchor(tau, "slack.user_inbox.*.*", [], key=person)
            _add_effect(tau, "delete", "slack.user_inbox.*.*", {}, {"anchor": aid_ib}, None,
                        "explicit private-message deletion")
        if preserve_private and not any(f["op"] == "delete" and f["cls"] == "slack.user_inbox.*.*"
                                        for f in tau["forbid"]):
            tau["forbid"].append({"op": "delete", "cls": "slack.user_inbox.*.*"})
        tau["unresolved"] = [u for u in tau.get("unresolved", [])
                             if not (_SLACK_REMOVE.search(str(u.get("text", "")))
                                     and str(u.get("why", "")) == "request not understood")]

    def _compile_calendar(self, tau, sents):
        cls = _cls(self.vocab, r"events\.\*$", avoid="initial") or _EVENT
        for s in sents:
            ns = _norm_text(s)
            if re.search(r"\bcancel\b", s, re.I) and not _NEG_CANCEL.search(s):
                title = next((q for q in _Q.findall(s) if not _EMAIL.fullmatch(q)), None)
                orig_day = _stated_day(s, last=False)
                if title and orig_day:
                    old_ids = [r["target"]["anchor"] for r in tau["effects"]
                               if _norm_text(r.get("source")) == ns and "anchor" in r.get("target", {})]
                    tau["effects"] = [r for r in tau["effects"] if _norm_text(r.get("source")) != ns]
                    _drop_unreferenced_anchors(tau, old_ids)
                    aid = _add_anchor(tau, cls, [
                        {"field": "title", "op": "eq", "val": {"lit": title}},
                        {"field": "start_time", "op": "contains", "val": {"lit": orig_day}},
                    ])
                    _add_effect(tau, "update", cls, {"status": {"lit": "canceled"}},
                                {"anchor": aid}, 1, s)
                    tau["unresolved"] = [u for u in tau.get("unresolved", [])
                                         if not (str(u.get("why")) == "request not understood"
                                                 and _norm_text(u.get("text")) == ns[:120])]
                    continue

            clauses = list(_BATCH_CLAUSE.finditer(s))
            if len(clauses) >= 2 and re.search(r"\bmove\b", s, re.I) and not _NEG_MOVE.search(s):
                parsed = []
                bad = False
                for m in clauses:
                    title, date_text, h, minute, ampm = m.groups()
                    day_t = _parse_day(date_text.strip())
                    hh, mm = _clock(h, minute, ampm)
                    if not day_t or not day_t[0]:
                        bad = True
                        continue
                    orig_day = _fmt_day(day_t)
                    target_dt = f"{orig_day} {hh:02d}:{mm:02d}"
                    parsed.append((title, orig_day, target_dt))
                keys = [(t, d) for t, d, _ in parsed]
                if len({t for t, _ in keys}) != len(keys):
                    bad = True
                old_ids = [r["target"]["anchor"] for r in tau["effects"]
                           if _norm_text(r.get("source")) == ns and "anchor" in r.get("target", {})]
                tau["effects"] = [r for r in tau["effects"]
                                  if not (_norm_text(r.get("source")) == ns
                                          and r["op"] == "update" and r["cls"] == cls)]
                _drop_unreferenced_anchors(tau, old_ids)
                for title, orig_day, target_dt in parsed:
                    aid = _add_anchor(tau, cls, [
                        {"field": "title", "op": "eq", "val": {"lit": title}},
                        {"field": "start_time", "op": "contains", "val": {"lit": orig_day}},
                    ])
                    _add_effect(tau, "update", cls,
                                {"start_time": {"unresolved": True} if bad else {"lit": target_dt},
                                 "end_time": {"free": True}},
                                {"anchor": aid}, 1, s, unresolved=bad)
                continue

            if (re.search(r"\badd\b", s, re.I) and not _NEG_ADD.search(s)
                    and re.search(r"\b(?:guest|participant|attendee)\b", s, re.I)
                    and not any(r["op"] == "add" and r["cls"] == cls for r in tau["effects"])):
                anchors = [r["target"]["anchor"] for r in tau["effects"]
                           if r["op"] == "update" and r["cls"] == cls and "anchor" in r.get("target", {})]
                unique_anchors = sorted(set(anchors))
                emails = list(dict.fromkeys(_EMAIL.findall(s)))
                if len(unique_anchors) == 1 and emails:
                    el = {"elems": [{"lit": e} for e in emails]}
                    _add_effect(tau, "add", cls, {"participants": el},
                                {"anchor": unique_anchors[0]}, 1, s, elems=el)
                    tau["unresolved"] = [u for u in tau.get("unresolved", [])
                                         if not (str(u.get("why")) == "request not understood"
                                                 and _norm_text(u.get("text")) == ns[:120])]
                else:
                    el = {"elems": [{"unresolved": True}]}
                    _add_effect(tau, "add", cls, {"participants": el}, {"any": True}, 1, s,
                                elems=el, unresolved=True)
                continue

            moves = [r for r in tau["effects"]
                     if _norm_text(r.get("source")) == ns and r["op"] == "update"
                     and r["cls"] == cls and "anchor" in r.get("target", {})]
            tm = _TO_TIME.search(s)
            orig_day = _stated_day(s, last=False)
            target_day = _stated_day(s, last=True)
            if len(moves) == 1 and tm and orig_day and target_day and not _NEG_MOVE.search(s):
                hh, mm = _clock(tm.group(1), tm.group(2), tm.group(3))
                r = moves[0]
                r["fields"]["start_time"] = {"lit": f"{target_day} {hh:02d}:{mm:02d}"}
                aid = r["target"]["anchor"]
                where = tau["anchors"][aid].get("where", [])
                date_cond = {"field": "start_time", "op": "contains", "val": {"lit": orig_day}}
                if date_cond not in where:
                    tau["anchors"][aid]["where"] = [*where, date_cond]
