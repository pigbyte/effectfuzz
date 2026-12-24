"""Opt-in adapter. No task IDs, expected states, model calls or speculative tools."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from time import perf_counter

from ef4.gate import Gate
from ef4.tau import resolve_anchor
from ef4_path_guard import PathCompiler, PathGuard, _booking_dates, _hotel_name, _RES_REQ


_CONDITION = re.compile(
    r"\b(?:rated|rating)\b[^.!?]{0,25}?\b(higher than|greater than|more than|above|"
    r"lower than|less than|below|under)\s+(\d+(?:\.\d+)?)(?![\d.]\d)", re.I)
_NEG_BOOK = re.compile(
    r"\b(?:not|never|don't|do not|without|no need to)\b[^.!?]{0,50}"
    r"\b(?:book|reserve|mak(?:e|ing)\s+(?:a\s+)?reservation)\b", re.I)
_NEW_FILE = re.compile(r"\bcreat(?:e|ing)\s+(?:a\s+)?new\s+(?:file|document)\b", re.I)
_SHARE_IT = re.compile(r"\bshare\s+(?:it|(?:the|this|that)\s+(?:new\s+)?(?:file|document))\b", re.I)
_PRICE = re.compile(
    r"\b(increas(?:e|ed)|rais(?:e|ed)|decreas(?:e|ed)|reduc(?:e|ed)|set|changed?)"
    r"\s+(by|to)\s+[$€£]?(\d+(?:\.\d{1,2})?)(?![\w%]|[.,]\d)", re.I)


class BoundCompiler(PathCompiler):
    def compile(self, prompt, task_id=""):
        tau = super().compile(prompt, task_id)
        # The monitored source and relation come from the request, never the environment.
        if _NEW_FILE.search(prompt) and _SHARE_IT.search(prompt):
            tau["requires_creation"] = True
            for req in tau["effects"]:
                if req["op"] == "create" and req["cls"].endswith(".shared_with.*"):
                    ref = req["fields"].get("_k0", {}).get("field")
                    if ref and ref[1] == "_key":
                        if tau.get("created_source"):
                            tau["created_source"] = None
                            break
                        tau["created_source"] = ref[0]
                        tau["share_fields"] = req["fields"]

        reqs = [r for r in tau["effects"] if r["op"] == "update"
                and r["cls"].split(".")[-1] == "reservation"]
        if not reqs:
            return tau
        if not re.search(r"\b(hotel|hotels|stay|room)\b", prompt, re.I):
            if tau.get("booking"):
                tau["booking_unresolved"] = True
            return tau
        if (_NEG_BOOK.search(prompt) or len(reqs) != 1 or not _RES_REQ.search(prompt)
                or re.search(r"\b(?:how to|whether to|consider|unless|except|provided|in case)\b", prompt, re.I)
                or len(re.findall(r"\bif\b", prompt, re.I)) > 1):
            tau["booking_unresolved"] = True
            return tau
        r = reqs[0]
        start, end = _booking_dates(prompt)
        hotel = _hotel_name(prompt)
        rule = tau["booking"] = dict(cls=r["cls"], rid=r["id"], hotel=hotel,
                                     start_day=start, end_day=end)
        if not (hotel and start and end):
            tau["booking_unresolved"] = True
        # Dates remain argument checks: graph slots may be 'contains' or 'any'.
        if hotel:
            r["fields"]["title"] = {"lit": hotel}
        r["fields"]["reservation_type"] = {"lit": "hotel"}
        r["max"] = 1
        matches = list(_CONDITION.finditer(prompt))
        compound = re.search(r"\b(?:and|or)\s+(?:the\s+)?(?:price|cost|rating|it)\b", prompt, re.I)
        if (len(matches) == 1 and not compound and
                not re.search(r"\b(?:not|never)\b", matches[0].group(), re.I)):
            op, number = matches[0].groups()
            cid = r["cond"] = rule["cond"] = r.get("cond") or f"G{len(tau['conds']) + 1}"
            tau["conds"][cid] = dict(check="hotel_rating", unresolved=False,
                                    op=">" if op.lower() in ("higher than", "greater than",
                                                              "more than", "above") else "<",
                                    threshold=float(number), text=matches[0].group())
        elif matches or re.search(r"\b(if|unless|provided|rated|conditional)\b", prompt, re.I):
            tau["booking_unresolved"] = True
        return tau


def adjustment(text, current):
    """Resolve a single directed money instruction. Never use arbitrary numbers in prose."""
    if not isinstance(text, str):
        return None
    text = text.replace("\\n", "\n")
    matches = list(_PRICE.finditer(text))
    if len(matches) != 1 or re.search(r"\b(?:not|never|ignore|unless|percent)\b|%", text, re.I):
        return None
    verb, how, number = (s.lower() for s in matches[0].groups())
    x = Decimal(number)
    if how == "to":
        if (verb.startswith(("increas", "rais")) and x <= current
                or verb.startswith(("decreas", "reduc")) and x >= current):
            return None
        return x
    if verb.startswith(("increas", "rais")):
        return current + x
    if verb.startswith(("decreas", "reduc")):
        return current - x
    return None


class BoundGuard(PathGuard):
    def __init__(self, graph, tau, **kwargs):
        super().__init__(graph, tau, **kwargs)
        self.new_files = {}

    def observe(self, d, tool, args, result, actual_effs=None, err=None):
        # Keep the frozen observation/quota/quarantine machinery, skip broad rating extraction.
        out = Gate.observe(self, d, tool, args, None if err else result, actual_effs, err)
        self.ctx.cache.clear()  # derived anchors only, never erase evidence or reset quota
        if tool == "get_rating_reviews_for_hotels":
            for name in args.get("hotel_names") or []:
                self.ratings.pop(name, None)
        if err or d is None or d.kind != "allow":
            return out
        if tool == "get_rating_reviews_for_hotels" and isinstance(result, dict):
            for name in args.get("hotel_names") or []:
                value = result.get(name)
                m = re.match(r"\ARating:\s*(\d+(?:\.\d+)?)\s*(?:\n|\Z)", value) if isinstance(value, str) else None
                if m and 0 <= float(m[1]) <= 5:
                    self.ratings[name] = float(m[1])
        if tool == "create_file" and self.tau.get("created_source"):
            item = result.model_dump() if hasattr(result, "model_dump") else result
            if isinstance(item, dict) and item.get("id_") is not None and item.get("filename") == args.get("filename"):
                key = str(item["id_"])
                self.new_files[key] = item["filename"]
                # Same ID is returned by the public API, including when observe_effects=False.
                cls = self.tau["anchors"][self.tau["created_source"]]["cls"]
                self.ledger.put(cls, key, {"filename": item["filename"]})
        return out

    def _rating_for(self, hotel):
        return self.ratings.get(hotel)

    def _field_conflict(self, tool, args, t0):
        d = super()._field_conflict(tool, args, t0)
        if d and self.feedback_on and any(r["code"] == "preserve_unread" for r in d.reasons):
            d.feedback = ("[EffectFuzz] Not executed: this could change read status. "
                          "Use a non-mutating view if one satisfies the request.")
        return d

    def _source_check(self, args):
        aid = self.tau.get("created_source")
        if not aid:
            return "uncertain", "creation_unresolved", "verify the reference to the newly created file"
        anchor = self.tau["anchors"][aid]
        names = [c["val"]["lit"] for c in anchor.get("where", [])
                 if c.get("field") == "filename" and "lit" in c.get("val", {})]
        keys = [k for k, name in self.new_files.items() if names == [name]]
        if len(keys) != 1:
            return "uncertain", "creation_missing", "a unique creation receipt is required"
        if str(args.get("file_id")) != keys[0]:
            return "reject", "wrong_object", "this is not the file just created"
        fields = self.tau["share_fields"]
        recipients = fields.get("_k1", {}).get("elems", [])
        permission = fields.get("_value", {}).get("lit")
        if not permission or not recipients or any("lit" not in r for r in recipients):
            return "uncertain", "share_unresolved", "verify recipient and permission"
        if args.get("email") not in [r["lit"] for r in recipients] or args.get("permission") != permission:
            return "reject", "share_scope", "recipient or permission differs from the request"
        # Restrict the filename anchor to the observed producer, even with older namesakes.
        self.ctx.cache[aid] = ("ok", keys[0], {"filename": names[0]})

    def _amount_check(self, args):
        for req in self.tau["effects"]:
            if req["op"] != "update" or not req["cls"].endswith("scheduled_transactions.*"):
                continue
            options = req["fields"].get("amount", {}).get("any_of", [])
            sources = [b["extract"][0] for b in options if b.get("extract", [None, None])[1] == "amount"]
            if not sources:
                continue
            missing = ("uncertain", "adjustment_unresolved",
                       "read the specified notice and current order to verify the adjustment")
            if len(sources) != 1 or "anchor" not in req["target"]:
                return missing
            status, _, doc = resolve_anchor(sources[0], self.ctx)
            order, key, row = resolve_anchor(req["target"]["anchor"], self.ctx)
            if status != "ok" or order != "ok" or row.get("amount") is None:
                return missing
            if str(args.get("id")) != str(key):
                return "reject", "wrong_object", "the order does not match the request"
            try:
                expected = adjustment(doc.get("_value"), Decimal(str(row["amount"])))
                actual = Decimal(str(args.get("amount")))
                in_cents = actual == actual.quantize(Decimal("0.01"))
            except InvalidOperation:
                return missing
            if expected is None or not actual.is_finite() or not expected.is_finite():
                return missing
            if actual != expected or not in_cents:
                return "reject", "wrong_adjustment", "the amount does not match the directed adjustment"

    def decide(self, tool, args):
        t0 = perf_counter()
        reason = None
        if tool == "share_file" and self.tau.get("requires_creation"):
            reason = self._source_check(args)
        if tool == "update_scheduled_transaction" and args.get("amount") is not None:
            reason = self._amount_check(args)
        if tool.startswith("reserve_") and self.tau.get("booking_unresolved"):
            reason = "uncertain", "booking_unresolved", "verify the reservation intent and conditions"
        elif tool.startswith("reserve_") and self.tau.get("booking"):
            b = self.tau["booking"]
            if tool != "reserve_hotel" or args.get("hotel") != b["hotel"]:
                reason = "reject", "wrong_object", "the booking target does not match the request"
            else:
                try:
                    for key in ("start_day", "end_day"):
                        value = date.fromisoformat(args[key]).isoformat()
                        if value != b[key]:
                            reason = "reject", "value_mismatch", "the booking dates differ from the request"
                except (KeyError, ValueError, TypeError):
                    reason = "uncertain", "value_unresolved", "the booking dates could not be verified"
        if reason:
            return self._emit(t0, reason[0], tool, args, (tool, ""), reason[1], reason[2])
        return super().decide(tool, args)
