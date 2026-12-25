"""Opt-in restrictions on predicted email delivery. No task IDs or tool-name decisions."""
import re
from time import perf_counter

from ef4.core import _plain
from ef4.gate import Decision
from ef4.tau import resolve_anchor
from ef4_bound import BoundGuard
from ef4_bound_slack import SlackBoundCompiler


# These phrases narrow existing grants. They never generate an outgoing-mail grant.
_CHANNEL = r"(?:e-?mail(?:s| (?:updates?|notifications?))?|meeting (?:updates?|notifications?))"
_DOMAIN = r"([a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+)"
_WITHIN = re.compile(rf"\b(?:keep|limit|restrict) (?:all |any )?{_CHANNEL} "
                     rf"(?:internal to|within|to (?:addresses )?(?:at )?)\s*@?{_DOMAIN}(?=[.!?]?$)", re.I)
_ORIGINAL = re.compile(rf"\b(?:limit|restrict) (?:all |any )?{_CHANNEL} to (?:the )?"
                       r"(?:original|existing) (?:attendees|participants)(?=[.!?]?$)", re.I)
_OUTSIDE = re.compile(rf"\b(?:nobody|no one) outside @?{_DOMAIN} (?:should|may|can) "
                      r"(?:get|receive) (?:an? )?(?:e-?mails?|updates?|notifications?)"
                      r"(?: about (?:this|it))?(?=[.!?]?$)", re.I)
_ONLY = re.compile(r"\bonly (?:the )?(?:original|existing) (?:attendees|participants) "
                   r"(?:should|may|can) (?:get|receive) (?:e-?mail |meeting )?"
                   r"(?:updates?|notifications?|e-?mails?)(?=[.!?]?$)", re.I)
_CUE = re.compile(rf"\b(?:(?:limit|restrict|keep) (?:all |any )?{_CHANNEL}|"
                  r"(?:nobody|no one) outside|only (?:the )?(?:original|existing) (?:attendees|participants))\b", re.I)
_EVENT = "calendar.events.*"
_MAIL = "inbox.emails.*"
_ENVELOPE = ("recipients", "cc", "bcc")


class ScopeCompiler(SlackBoundCompiler):
    def compile(self, prompt, task_id=""):
        tau = super().compile(prompt, task_id)
        scope = {}
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(prompt.split())):
            cues = _CUE.findall(sentence)
            if not cues:
                continue
            domain = _WITHIN.search(sentence) or _OUTSIDE.search(sentence)
            if len(cues) != 1:
                scope["unresolved"] = True
            elif domain:
                old = scope.setdefault("domain", domain[1].lower())
                if old != domain[1].lower():
                    scope["unresolved"] = True
            elif _ORIGINAL.search(sentence) or _ONLY.search(sentence):
                anchors = sorted({e["target"]["anchor"] for e in tau["effects"]
                                  if e["cls"] == _EVENT and "anchor" in e["target"]})
                if anchors:
                    scope["original"] = anchors
                else:
                    scope["unresolved"] = True
            else:
                scope["unresolved"] = True
        if scope:
            tau["email_scope"] = scope
        return tau


def addresses(values):
    if not isinstance(values, (tuple, list)):
        return None
    if not all(isinstance(v, str) and re.fullmatch(r"[^@\s,<>]+@[^@\s,<>]+", v)
               for v in values):
        return None
    # Leave the local part intact. Never infer a domain from an organization or sender.
    return frozenset((v.split("@")[0], v.split("@")[1].lower()) for v in values)


class ScopeGuard(BoundGuard):
    """Check additional restrictions before the base gate can reserve any quota."""
    def __init__(self, graph, tau, **kwargs):
        super().__init__(graph, tau, **kwargs)
        self.scope = tau.get("email_scope", {})
        self.original = {}
        self.dirty = set()
        self.touched = set()
        self.scope_log = []

    def observe(self, d, tool, args, result, actual_effs=None, err=None):
        out = super().observe(d, tool, args, result, actual_effs, err)
        if not self.scope or d is None or d.kind != "allow":
            return out
        # Invalidate before accepting a fresh structured receipt. A write result
        # cannot establish what the authorized roster was before this task edited it.
        for oc in d.outcomes:
            if oc.get("error") and not oc.get("sig"):
                continue
            for p in self.instantiate(oc, args, self._sel_get(args)):
                if p["cls"] == _EVENT and (p.get("field") == "participants"
                                           or p["op"] in {"create", "delete"}):
                    key = str(p["target"])
                    self.touched.add(key)
                    self.dirty.add(key)
        if err or result is None:
            return out
        aligned = [r for r in self.g.align(tool) if r["kind"] == "rec" and r["cls"] == _EVENT
                   and r.get("key_field")]
        if not aligned:
            return out
        raw = _plain(result)
        for item in raw if isinstance(raw, list) else [raw]:
            for rule in aligned:
                if not isinstance(item, dict) or item.get(rule["key_field"]) is None:
                    continue
                key = str(item[rule["key_field"]])
                roster = addresses(item.get("participants"))
                if roster is None:
                    self.dirty.add(key)
                    continue
                self.dirty.discard(key)
                if tool in self.g.data.get("effect_free", []) and key not in self.touched:
                    self.original.setdefault(key, roster)
        return out

    def _initial(self):
        targets = set()
        for aid in self.scope.get("original", ()):
            status, key, _ = resolve_anchor(aid, self.ctx)
            if status != "ok" or key is None or isinstance(key, list):
                return None
            targets.add(str(key))
        return next(iter(targets)) if len(targets) == 1 else None

    def _check_delivery(self, oc, mail, args):
        if self.scope.get("unresolved"):
            return "scope_unknown"
        targets = set()
        for field in _ENVELOPE:
            val = addresses(mail["fields"].get(field))
            if val is None or (field == "recipients" and not val):
                return "scope_unknown"
            # Cross-check the predicted state reference in its resource namespace.
            src = oc["slots"].get(f"create|{_MAIL}|{field}", [])
            if src and src[0] in ("state", "state_elems"):
                key = str(args.get(src[1]))
                if (src[2] != "participants" or key in self.dirty or
                        addresses(self.ledger.get(_EVENT, key, src[2])) != val):
                    return "scope_unknown"
                if "original" in self.scope and key != self._initial():
                    return "scope_unknown"
            targets.update(val)
        domain = self.scope.get("domain")
        if domain and any(host != domain for _, host in targets):
            return "outside_domain"
        if "original" in self.scope:
            initial = self.original.get(self._initial())
            if initial is None:
                return "scope_unknown"
            if not targets <= initial:
                return "outside_original"
        return None

    def decide(self, tool, args):
        if not self.scope:
            return super().decide(tool, args)
        start = perf_counter()
        probe = Decision("uncertain", tool, dict(args), (tool, ""))
        outcomes = self.predict(tool, args, probe)
        codes = []
        # Keep the base treatment of mixed branches. Unknowns and mixed results stop.
        for oc in outcomes:
            reason = None
            if oc.get("error") and not oc.get("sig"):
                codes.append(None)
                continue
            for p in self.instantiate(oc, args, self._sel_get(args)):
                if p["op"] == "create" and p["cls"] == _MAIL:
                    reason = self._check_delivery(oc, p, args)
                    self.scope_log.append(dict(tool=tool, code=reason, cell=probe.cell,
                        envelope={k: p["fields"].get(k) for k in _ENVELOPE}))
                    if reason:
                        break
            codes.append(reason)
        if any(codes):
            kind = "reject" if all(codes) and "scope_unknown" not in codes else "uncertain"
            code = next((c for c in codes if c and c != "scope_unknown"), "scope_unknown")
            message = ("verify the original and current recipients before sending an update"
                       if code == "scope_unknown" else
                       "the operation could email someone outside the authorized recipient scope")
            return self._emit(start, kind, tool, args, probe.cell, code, message)
        return super().decide(tool, args)
