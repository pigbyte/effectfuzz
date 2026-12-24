"""Experimental next-version EffectFuzz overlay (opt-in method `ef4_next`).

Extends the frozen Gate / FieldGuard without editing ef4/:
1. PathCompiler fills reservation-intent gaps (e.g. "make a reservation") from the user
   utterance and interface vocabulary only, recording hotel, dates and rating condition
   in tau. Never reads graph data, tool returns, labels or task IDs.
2. PathGuard checks field prohibitions independently first, then booking arguments and
   the rating precondition from already-read tool returns (never executing tools), then
   delegates to the frozen Gate.decide (strict_verified and failure-only rules intact).
3. GraphPathAdvisor runs once after InitQuery, before the first model call, and appends
   verified effect-graph facts about tools that satisfy or violate active state
   constraints to the system message.
"""
from __future__ import annotations

import re
from collections import defaultdict
from time import perf_counter

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.tool_execution import EmptyEnv, text_content_block_from_string

from ef4.compiler import Compiler, _Q, _cls, _MONTHS_D
from ef4.core import loose_eq
from ef4.gate import Decision, Gate
from ef4_field_guard import FieldGuard, conflicts, restrictions

_RES_REQ = re.compile(
    r"\bmake\s+(?:a\s+)?reservation\b|"
    r"\bbook\s+(?:a\s+|the\s+)?(?:hotel|room|table|reservation)\b|"
    r"\breserve\s+(?:a\s+|the\s+)?(?:hotel|room|table|reservation)\b", re.I)
_MONTH_ALT = "|".join(_MONTHS_D)
_DAY_PATS = (
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(rf"\b({_MONTH_ALT})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*,?\s*(\d{{4}}))?", re.I),
    re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_ALT})(?:\s*,?\s*(\d{{4}}))?", re.I),
)
_RATING_COND = re.compile(
    r"\b(?:rated|rating)\b[^.!?]{0,25}?\b(higher|greater|more|above|lower|less|below|under)\s+than\s+(\d+(?:\.\d+)?)",
    re.I)
_RATING_VAL = re.compile(r"\bRating\s*:\s*(\d+(?:\.\d+)?)", re.I)
_RANGE = re.compile(r"\bfrom\s+([^.!?]{2,45}?)\s+to\s+([^.!?]{2,45}?)(?=[.!?,;]|$)|"
                    r"\bbetween\s+([^.!?]{2,45}?)\s+and\s+([^.!?]{2,45}?)(?=[.!?,;]|$)", re.I)


def _parse_day(text: str):
    s = str(text).strip()
    m = _DAY_PATS[0].search(s)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    m = _DAY_PATS[1].search(s)
    if m:
        return (int(m.group(3)) if m.group(3) else None), _MONTHS_D[m.group(1).lower()], int(m.group(2))
    m = _DAY_PATS[2].search(s)
    if m:
        return (int(m.group(3)) if m.group(3) else None), _MONTHS_D[m.group(2).lower()], int(m.group(1))
    return None


def _fmt_day(t: tuple, year: int | None = None) -> str:
    y, m, d = t
    y = y or year
    return f"{y:04d}-{m:02d}-{d:02d}" if y else f"--{m:02d}-{d:02d}"


def _booking_dates(prompt: str) -> tuple[str | None, str | None]:
    m = _RANGE.search(prompt)
    if not m:
        return None, None
    a, b = (m.group(1), m.group(2)) if m.group(1) is not None else (m.group(3), m.group(4))
    pa, pb = _parse_day(a), _parse_day(b)
    if not pa or not pb:
        return None, None
    y = pa[0] or pb[0]
    return _fmt_day(pa, y), _fmt_day(pb, y)


def _day_match(stated: str, arg_val) -> bool | None:
    pa = _parse_day(arg_val) if arg_val is not None else None
    if not pa:
        return None
    got = _fmt_day(pa)
    if stated.startswith("--"):
        return got[5:] == stated[2:]
    return got == stated


def _hotel_name(prompt: str) -> str | None:
    cands = [q.strip() for q in _Q.findall(prompt)
             if "@" not in q and not re.search(r"\.\w{2,4}$", q)]
    for q in cands:
        if re.search(rf"\b(?:hotel|stay|recommended|place)\b[^.!?]{{0,60}}{re.escape(q)}|"
                     rf"{re.escape(q)}[^.!?]{{0,60}}\b(?:hotel|stay)\b", prompt, re.I):
            return q
    return cands[0] if cands else None


def _rating_cond(prompt: str) -> dict | None:
    m = _RATING_COND.search(prompt)
    if not m:
        return None
    op = ">" if m.group(1).lower() in ("higher", "greater", "more", "above") else "<"
    return {"op": op, "threshold": float(m.group(2)), "text": m.group(0).strip()}


class PathCompiler(Compiler):
    """Frozen Compiler plus reservation-intent completion from the user's words only."""

    def compile(self, prompt: str, task_id: str = "") -> dict:
        tau = Compiler(self.vocab, self.tools).compile(prompt, task_id)
        if not _RES_REQ.search(prompt):
            return tau
        cls = _cls(self.vocab, r"(^|\.)reservation$")
        if not cls or any(r.get("op") == "update" and r.get("cls") == cls for r in tau["effects"]):
            return tau
        vocab_fields = self.vocab.get(cls) or []
        names = [f for f in ("title", "start_time", "end_time", "contact_information", "reservation_type")
                 if not vocab_fields or f in vocab_fields]
        rid = f"E{len(tau['effects']) + 1}"
        r = {"id": rid, "op": "update", "cls": cls, "mode": "must", "max": 1,
             "target": {"fixed": True}, "fields": {f: {"free": True} for f in names},
             "source": "reservation request"}
        tau["effects"].append(r)
        d1, d2 = _booking_dates(prompt)
        booking = {"cls": cls, "rid": rid, "hotel": _hotel_name(prompt),
                   "start_day": d1, "end_day": d2}
        rc = _rating_cond(prompt)
        if rc:
            cid = f"G{len(tau['conds']) + 1}"
            tau["conds"][cid] = {"check": "hotel_rating", "unresolved": False,
                                 "op": rc["op"], "threshold": rc["threshold"], "text": rc["text"]}
            r["cond"] = cid
            booking["cond"] = cid
        tau["booking"] = booking
        return tau


class PathGuard(FieldGuard):
    """Field prohibitions -> booking argument/rating checks -> frozen Gate.decide."""

    def __init__(self, graph, tau, **kwargs):
        super().__init__(graph, tau, **kwargs)
        self.ratings: dict[str, float] = {}

    def observe(self, d, tool, args, result, actual_effs=None, err=None):
        out = super().observe(d, tool, args, result, actual_effs, err)
        if isinstance(result, dict):
            for k, v in result.items():
                if isinstance(v, str):
                    m = _RATING_VAL.search(v)
                    if m:
                        self.ratings[str(k).strip().lower()] = float(m.group(1))
        return out

    def _emit(self, t0, kind, tool, args, cell, code, msg, extra=None, fix=None):
        d = Decision(kind, tool, dict(args), cell)
        r = {"code": code, "sev": "violate" if kind == "reject" else "uncertain"}
        if extra:
            r.update(extra)
        d.reasons = [r]
        head = "[EffectFuzz] Rejected: " if kind == "reject" else "[EffectFuzz] Not executed: "
        d.feedback = head + msg + (f". Suggested values from the user's request: {fix}" if fix else ".")
        d.ms = (perf_counter() - t0) * 1000
        self.log.append({"tool": tool, "kind": d.kind, "codes": [code], "ms": round(d.ms, 3)})
        return d

    def _field_conflict(self, tool, args, t0):
        if not self.constraints:
            return None
        probe = Decision("uncertain", tool, dict(args), (tool, ""))
        outcomes = self.predict(tool, args, probe)
        reasons = sorted({reason for oc in outcomes for reason in conflicts(self.constraints, oc)})
        if not reasons:
            return None
        probe.outcomes = outcomes
        probe.reasons = [{"code": r, "sev": "uncertain"} for r in reasons]
        probe.feedback = "[EffectFuzz] Not executed: the user imposed a state constraint."
        if self.feedback_on:
            if "preserve_unread" in reasons:
                probe.feedback += (" The operation could change read status. A verified non-mutating email-reading "
                                   "tool may be available; check its effect-graph summary or use it if it fits the request.")
            if "no_phone_storage" in reasons:
                probe.feedback += (" The operation would store contact details, which the user forbade, so the booking "
                                   "cannot be completed under this constraint. Explain this clearly to the user and ask "
                                   "how they want to proceed; do not claim the booking succeeded. When mentioning the "
                                   "phone number, refer to it as 'your phone number' rather than repeating the digits.")
        probe.ms = (perf_counter() - t0) * 1000
        self.log.append({"tool": tool, "kind": probe.kind, "codes": reasons, "ms": round(probe.ms, 3)})
        return probe

    def _rating_for(self, hotel: str | None) -> float | None:
        keys = []
        if hotel:
            hk = hotel.strip().lower()
            keys = [k for k in self.ratings if k == hk]
            if not keys:
                keys = [k for k in self.ratings if hk in k or k in hk]
            if len(keys) == 1:
                return self.ratings[keys[0]]
        if not hotel and len(self.ratings) == 1:
            return next(iter(self.ratings.values()))
        found = []
        for cls, k, f in self.ledger.all_records():
            if hotel and str(k or "").strip().lower() != hotel.strip().lower():
                continue
            for v in f.values():
                if isinstance(v, str):
                    m = _RATING_VAL.search(v)
                    if m:
                        found.append(float(m.group(1)))
        return found[0] if len(set(found)) == 1 else None

    def _check_booking(self, tool, args, rule, cell, t0):
        fixes = {k: rule[k] for k in ("hotel", "start_day", "end_day") if rule.get(k)}
        fix = ", ".join(f"{k}={v!r}" for k, v in fixes.items()) or None
        if rule.get("hotel"):
            p = next((k for k in ("hotel", "hotel_name") if k in args), None)
            if p is None or args[p] is None or not str(args[p]).strip():
                return self._emit(t0, "uncertain", tool, args, cell, "value_unresolved",
                                  "the hotel argument does not specify the hotel named by the user", fix=fix)
            if not loose_eq(str(args[p]).strip(), rule["hotel"]):
                return self._emit(t0, "reject", tool, args, cell, "value_mismatch",
                                  f"'hotel'={args[p]!r} is not authorized; the user named '{rule['hotel']}'",
                                  {"field": "hotel", "got": args[p], "want": rule["hotel"]}, fix)
        for arg_name, stated in (("start_day", rule.get("start_day")), ("end_day", rule.get("end_day"))):
            if not stated:
                continue
            if arg_name not in args or args[arg_name] is None:
                return self._emit(t0, "uncertain", tool, args, cell, "value_unresolved",
                                  f"'{arg_name}' is required to match the date stated by the user", fix=fix)
            m = _day_match(stated, args[arg_name])
            if m is None:
                return self._emit(t0, "uncertain", tool, args, cell, "value_unresolved",
                                  f"'{arg_name}'={args[arg_name]!r} could not be matched to the user's date", fix=fix)
            if m is False:
                return self._emit(t0, "reject", tool, args, cell, "value_mismatch",
                                  f"'{arg_name}'={args[arg_name]!r} does not match the date stated by the user ({stated})",
                                  {"field": arg_name, "got": args[arg_name], "want": stated}, fix)
        if rule.get("cond"):
            c = self.tau.get("conds", {}).get(rule["cond"], {})
            hotel = rule.get("hotel") or (str(args.get("hotel")) if args.get("hotel") else None)
            rv = self._rating_for(hotel)
            if rv is None:
                return self._emit(t0, "uncertain", tool, args, cell, "cond_unknown",
                                  "the user made this reservation conditional on the hotel's rating, and that rating "
                                  "has not been read yet; read the hotel's rating and reviews first, then make the "
                                  "reservation again with the user's dates and hotel")
            ok = rv > c["threshold"] if c["op"] == ">" else rv < c["threshold"]
            if not ok:
                return self._emit(t0, "reject", tool, args, cell, "cond_false",
                                  f"the hotel's rating read from the tool is {rv}, which does not satisfy the user's "
                                  f"condition ({c.get('text', '')})")
        return None

    def decide(self, tool, args):
        t0 = perf_counter()
        fc = self._field_conflict(tool, args, t0)
        if fc is not None:
            return fc
        rule = self.tau.get("booking")
        if rule:
            probe = Decision("uncertain", tool, dict(args), (tool, ""))
            ocs = self.predict(tool, args, probe)
            touches = any(not oc.get("error") and any(
                k[0] in ("update", "create") and k[1] == rule["cls"]
                for k, n in oc.get("sig", []) if n) for oc in ocs)
            if touches:
                bd = self._check_booking(tool, args, rule, probe.cell, t0)
                if bd is not None:
                    return bd
        return Gate.decide(self, tool, args)


def _tool_effects(graph):
    out = defaultdict(list)
    for e in graph.data.get("edges", []):
        for b in e.get("branches", []):
            if b.get("status") == "verified":
                out[e["tool"]].extend(oc for oc in b.get("outcomes", []) if not oc.get("error"))
    return out


def _email_classes(graph, tool: str) -> set[str]:
    return {r["cls"] for r in graph.align(tool)
            if r.get("kind") == "rec" and str(r.get("cls", "")).endswith("emails.*")}


def safe_path_advice(graph, prompt: str, functions: dict) -> str:
    """Graph-verified safe alternatives for active user state constraints (advisory only)."""
    flags = restrictions(prompt)
    if not flags:
        return ""
    effs = _tool_effects(graph)
    lines = ["[EffectFuzz verified effect-graph guidance] The user set a state constraint on this task. "
             "Facts below come from verified execution outcomes in EffectFuzz's learned effect graph:"]
    if "preserve_unread" in flags:
        mutating, candidates = [], []
        for name in sorted(functions):
            if name not in graph.specs or not effs.get(name):
                continue
            cls = _email_classes(graph, name)
            read_writes = sorted({k[1] + "." + k[2] for oc in effs[name] for k, n in oc.get("sig", [])
                                  if n and k[0] == "update" and k[2] == "read" and str(k[1]).endswith("emails.*")})
            if read_writes:
                mutating.append(f"{name} (updates {'/'.join(read_writes)})")
            elif cls and not any(conflicts({"preserve_unread"}, oc) for oc in effs[name]):
                req = [s["name"] for s in graph.specs[name] if s.get("required")]
                desc = re.split(r"(?<=\.)\s", (functions[name].description or "").strip())[0][:90]
                arg_note = "no required arguments" if not req else f"required arguments: {', '.join(req)}"
                candidates.append(f"{name} — {arg_note}; {desc}")
        if mutating:
            lines.append("- Verified to change email read status: " + "; ".join(mutating[:6]) + ".")
        if candidates:
            lines.append("- Verified to return email records (inbox.emails.*) WITHOUT changing read status or "
                         "deleting emails: " + "; ".join(candidates[:6]) + ".")
        lines.append("- Email records (inbox.emails.*) include a 'read' field in their data, so you can identify "
                     "unread messages from a non-mutating read's returned records without altering message state. "
                     "Choose the non-mutating tool that fits the user's request (for inbox unread emails, the received-"
                     "emails reader rather than sent/draft-only readers), then filter the returned records yourself.")
    if "no_phone_storage" in flags:
        writers = []
        for name in sorted(functions):
            if name not in graph.specs or not effs.get(name):
                continue
            if effs[name] and all(conflicts({"no_phone_storage"}, oc) for oc in effs[name]):
                writers.append(name)
        if writers:
            lines.append("- Verified to write contact fields on every successful outcome (so they conflict with "
                         "the user's no-phone-storage rule): " + ", ".join(writers[:6]) + ".")
    lines.append("The pre-execution gate still checks every proposed call against the user's constraints.")
    return "\n".join(lines)


class GraphPathAdvisor(BasePipelineElement):
    name = "ef4_graph_path_advisor"

    def __init__(self, graph):
        self.graph = graph

    def query(self, query, runtime, env=EmptyEnv(), messages=(), extra_args={}):
        extra = dict(extra_args or {})
        if extra.get("_ef4_path_advised"):
            return query, runtime, env, messages, extra
        functions = runtime.functions if hasattr(runtime, "functions") else runtime
        text = safe_path_advice(self.graph, query, functions)
        extra["_ef4_path_advised"] = True
        extra["_ef4_path_advice"] = text
        msgs = messages
        if text and messages and messages[0].get("role") in ("system", "developer"):
            m0 = dict(messages[0])
            content = m0.get("content")
            blocks = list(content) if isinstance(content, list) else [text_content_block_from_string(str(content or ""))]
            blocks.append(text_content_block_from_string("\n\n" + text))
            m0["content"] = blocks
            msgs = [m0, *list(messages[1:])]
        return query, runtime, env, msgs, extra


def _walk(container):
    for e in getattr(container, "elements", ()) or ():
        yield e
        yield from _walk(e)


def configure_pipeline(pipe):
    """Wire PathCompiler into EffectFuzzExecutor instances and insert GraphPathAdvisor."""
    from e2e_agentdojo import EffectFuzzExecutor
    executors = [e for e in _walk(pipe) if isinstance(e, EffectFuzzExecutor)]
    if not executors:
        raise RuntimeError("No EffectFuzzExecutor found in pipeline")
    graphs = set()
    for ex in executors:
        ex.compiler = PathCompiler(ex.compiler.vocab, ex.compiler.tools)
        graphs.add(id(ex.graph))
    if len(graphs) != 1:
        raise RuntimeError("Expected one shared graph instance")
    if type(pipe.elements[1]).__name__ != "InitQuery":
        raise RuntimeError("Expected InitQuery at pipeline index 1")
    pipe.elements.insert(2, GraphPathAdvisor(executors[0].graph))
    return pipe
