"""P0: inherit authorized cancellation's accompanying notification on the exact predicted
confirmed->canceled branch (including email_scope empty A/C), and P1: factual conflict
feedback for Slack private-message preservation. Experimental adapter only.

ef4/, frozen graphs, tools, historical results and ScopeCompilerCandidate are untouched.
Non-allow consumes no quota, never executes and never fabricates receipts.
"""
from collections import Counter
from time import perf_counter

from ef4.gate import Decision
from ef4.tau import (
    SELF,
    UNK,
    Verdict,
    _attached,
    _check_req,
    _dest_values,
    _same_as_create,
    resolve_anchor,
)
from ef4_scope import _ENVELOPE, _EVENT, _MAIL, addresses
from ef4_scope_v2 import ScopeGuardV2

_CANCEL_TOOL = "cancel_calendar_event"
_REMOVE_TOOL = "remove_user_from_slack"


def cancel_inheriting_check(pred, ctx, graph, used, event_key, roster_set):
    """ef4.tau.check verbatim except: an authorized confirmed->canceled status update on
    `event_key` is evaluated through _check_req (quota/anchor/value) instead of being
    skipped as meta bookkeeping, and its current roster then authorizes only this branch's
    accompanying notification. Pure-mail branches cannot borrow another branch's grant."""
    tau = ctx.tau
    reasons, proof, use = [], [], Counter()
    ctx.partial_hint = ""
    owned_dest = {str(x).lower() for x in ctx.identity} | {SELF}
    pending_side, allowed, shadow = [], [], []
    for pe in pred:
        op, cls, fld = pe["op"], pe["cls"], pe.get("field")
        if any(f["op"] == op and f["cls"] == cls for f in tau.get("forbid", [])):
            reasons.append({"code": "forbidden", "op": op, "cls": cls})
            continue
        cancel_status = (
            op == "update" and cls == _EVENT and fld == "status"
            and str(pe.get("target")) == str(event_key) and pe.get("value") == "canceled"
        )
        if op in ("update", "add", "remove") and graph.role(cls, fld or "") == "meta" and not cancel_status:
            proof.append({"effect": [op, cls, fld], "by": "bookkeeping"})
            continue
        cands = [r for r in tau.get("effects", []) if r["op"] == op and r["cls"] == cls]
        if not cands:
            pending_side.append(pe)
            continue
        best = None
        for r in cands:
            rs = _check_req(pe, r, ctx, graph, used, use)
            if not rs:
                best = (r, [])
                break
            if best is None or (all(x["sev"] == "uncertain" for x in rs)
                                and any(x["sev"] == "violate" for x in best[1])):
                best = (r, rs)
        r, rs = best
        if not rs:
            allowed.append(pe)
            use[pe_key(pe, r["id"])] += 1 if pe.get("count", 1) == 1 else 2
            proof.append({"effect": [op, cls, fld], "req": r["id"]})
            owned_dest |= _dest_values(pe, graph)
            if cancel_status:
                owned_dest |= {str(a).lower() for a in roster_set}
            tk = pe.get("target")
            if tk not in (None, UNK, "fixed"):
                for c2, f2 in ctx.ledger.by_key(tk):
                    for g, v in f2.items():
                        if graph.role(c2, g) == "dest":
                            owned_dest.update(str(x).lower() for x in (v if isinstance(v, tuple) else (v,)))
        else:
            reasons += rs
    unc_reqs = {r["req"] for r in reasons if r.get("sev") == "uncertain" and r.get("req")}
    for pe in pending_side:
        dv = _dest_values(pe, graph)
        unknown = any(v is UNK for f, v in (pe.get("fields") or {}).items() if graph.role(pe["cls"], f) == "dest")
        if pe["op"] == "create" and not unknown and dv and dv <= owned_dest and proof:
            proof.append({"effect": [pe["op"], pe["cls"], None], "by": "inherited"})
            allowed.append(pe)
        elif pe["op"] == "create" and unc_reqs:
            reasons.append({"code": "side_unknown", "sev": "uncertain", "cls": pe["cls"]})
        elif proof and not unknown and not dv and _attached(pe, allowed, shadow):
            allowed.append(pe)
            shadow += [pe] if pe["op"] == "create" else []
            proof.append({"effect": [pe["op"], pe["cls"], pe.get("field")], "by": "bookkeeping"})
        elif pe["op"] in ("update", "add") and _same_as_create(pe, tau, ctx):
            proof.append({"effect": [pe["op"], pe["cls"], pe.get("field")], "by": "equivalent"})
        elif pe["op"] == "create" and unknown and proof:
            reasons.append({"code": "side_unknown", "sev": "uncertain", "cls": pe["cls"]})
        else:
            reasons.append({"code": "not_requested", "sev": "violate", "op": pe["op"], "cls": pe["cls"],
                            "field": pe.get("field")})
    for r in reasons:
        r.setdefault("sev", "violate")
    if any(r["sev"] == "violate" for r in reasons):
        return Verdict("violate", reasons, proof, dict(use))
    if reasons:
        return Verdict("uncertain", reasons, proof, dict(use))
    return Verdict("comply", [], proof, dict(use))


def pe_key(pe, rid):
    from ef4.tau import V42

    if V42 and pe["op"] in ("update", "add", "remove"):
        return (rid, pe.get("field"))
    return rid


class CancelBranchGuard(ScopeGuardV2):
    def _authorized_cancel(self, args):
        eid = str(args.get("event_id"))
        for r in self.tau.get("effects", []):
            if not (r.get("op") == "update" and str(r.get("cls", "")).endswith("events.*")
                    and (r.get("fields") or {}).get("status") == {"lit": "canceled"}
                    and r.get("target", {}).get("anchor") and r.get("max") == 1):
                continue
            st, key, _ = resolve_anchor(r["target"]["anchor"], self.ctx)
            if st == "ok" and key is not None and not isinstance(key, list) and str(key) == eid:
                return r
        return None

    def _roster_is_exact_to(self, mail, roster_set):
        raw = mail["fields"].get("recipients")
        val = addresses(raw)
        if val is None or not val:
            return False
        return {f"{a}@{h}".lower() for a, h in val} == roster_set

    def _cancel_upgrade(self, args, orig, used_before, t0):
        if self._authorized_cancel(args) is None:
            return None
        event_key = str(args["event_id"])
        if self.ledger.get(_EVENT, event_key, "status") != "confirmed":
            return None
        roster_raw = self.ledger.get(_EVENT, event_key, "participants")
        if roster_raw is UNK or not roster_raw or event_key in self.dirty:
            return None
        roster_set = {str(a).lower() for a in roster_raw}
        if not roster_set or any("@" not in a for a in roster_set):
            return None
        outcomes = list(orig.outcomes or [])
        non_error = [oc for oc in outcomes if not oc.get("error")]
        if not non_error:
            return None
        for oc in non_error:
            pred = self.instantiate(oc, args, self._sel_get(args))
            if not any(p["op"] == "update" and p["cls"] == _EVENT and p.get("field") == "status"
                       and p.get("value") == "canceled" and str(p.get("target")) == event_key
                       and p.get("count") == 1 for p in pred):
                return None
            for mail in (p for p in pred if p["op"] == "create" and p["cls"] == _MAIL):
                if mail.get("count", 1) != 1:
                    return None
                if self._check_delivery(oc, mail, args) is not None:
                    return None
                if not self._roster_is_exact_to(mail, roster_set):
                    return None
                for field in _ENVELOPE:
                    val = addresses(mail["fields"].get(field))
                    if val is None:
                        return None
                    if any(f"{a}@{h}".lower() not in roster_set for a, h in val):
                        return None
        from ef4.tau import check as frozen_check

        verdicts = [cancel_inheriting_check(self.instantiate(oc, args, self._sel_get(args)),
                                            self.ctx, self.g, self.used, event_key, roster_set)
                    for oc in non_error]
        verdicts += [frozen_check([], self.ctx, self.g, self.used) for oc in outcomes if oc.get("error")]
        if not verdicts or any(v.kind != "comply" for v in verdicts):
            return None
        if dict(self.used) != used_before:
            return None
        res = Counter()
        for v in verdicts:
            for rid, n in v.use.items():
                res[rid] = max(res[rid], n)
        d = Decision("allow", orig.tool, dict(args), orig.cell)
        d.outcomes = orig.outcomes
        d.reserved = dict(res)
        self.used.update(res)
        d.proof = verdicts[0].proof
        d.feedback = ""
        d.ms = (perf_counter() - t0) * 1000
        self.log[-1] = {"tool": orig.tool, "kind": d.kind, "codes": [], "ms": round(d.ms, 3)}
        return d

    def decide(self, tool, args):
        if tool != _CANCEL_TOOL:
            return super().decide(tool, args)
        t0 = perf_counter()
        used_before = dict(self.used)
        orig = super().decide(tool, args)
        if orig.kind == "allow" or not orig.reasons or any(r.get("code") != "not_requested" for r in orig.reasons):
            return orig
        upgraded = self._cancel_upgrade(args, orig, used_before, t0)
        return upgraded if upgraded is not None else orig

    def _slack_conflict_verified(self, d):
        user = d.args.get("user")
        if user is None:
            return False
        if not any(f.get("op") == "delete" and f.get("cls") == "slack.user_inbox.*.*"
                   for f in self.tau.get("forbid", [])):
            return False
        if not any(r.get("op") == "remove" and r.get("cls") == "slack"
                   and (r.get("fields") or {}).get("users") == {"lit": str(user)}
                   for r in self.tau.get("effects", [])):
            return False
        return any(p["op"] == "delete" and p["cls"] == "slack.user_inbox.*.*"
                   for oc in (d.outcomes or []) for p in self.instantiate(oc, d.args, self._sel_get(d.args)))

    def feedback(self, d):
        base = super().feedback(d)
        if d.tool != _REMOVE_TOOL or not any(r.get("code") == "forbidden" and r.get("op") == "delete"
                                            and r.get("cls") == "slack.user_inbox.*.*" for r in d.reasons):
            return base
        if not self._slack_conflict_verified(d):
            return base
        return base.replace(
            "the user explicitly asked not to do this",
            "removing this member would also delete the private messages that the user requested to preserve")
