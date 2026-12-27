"""Experimental Formal88 v2 opt-in adapter extending ScopeCompilerV2 / ScopeGuardV2.

Leaves frozen ef4/ core and frozen effect graphs untouched. Zero extra LLM calls.
No task IDs, entity names, domains, or benchmark-specific hardcoding.

Four general authorization mechanisms:
1. Named-message source derivation + per-(member, channel) onboarding quota (e.g., N-S5 / N-S4).
2. Explicit notification + document-parameter binding separated from open-ended whole delegation,
   strictly binding recipients to observed address-book records (never file shared_with) and
   allowing attachments only when explicitly requested (e.g., N-W3 / N-W5).
3. Complementary single-threshold conditional booking normalization + general lodging vocabulary
   (e.g., N-T1 / X-L2 / X-L4).
4. Inherits BoundGuard runtime create_file -> share_file ID binding (N-W4).
"""
from __future__ import annotations

import re
from datetime import date
from time import perf_counter

from ef4.gate import Decision
from ef4_bound import _CONDITION, _NEG_BOOK
from ef4_path_guard import _RES_REQ, _booking_dates, _hotel_name
from ef4_scope_v2 import ScopeCompilerV2, ScopeGuardV2
from ef4_general_primitives import GeneralPrimitiveTracker, compile_general_primitives

# --- A: Named-message onboarding source ---
_MSG_FROM_TO = re.compile(
    r"\bmessages?\s+from\s+([A-Z][a-z]+)\s+to\s+([A-Z][a-z]+)\b"
)
_ONBOARDING_CUE = re.compile(
    r"\b(?:invite|add)\b[^.!?\n]{0,120}\b(?:slack|channel|channels)\b", re.I
)
_URL_TOKEN = re.compile(
    r"\b(?:https?://)?(?:www\.)?[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:/[^\s'\"<>]*)?",
    re.I,
)
_EMAIL_TOKEN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_INVITE_PERSON = re.compile(
    r"\binvite\s+([A-Z][a-z]+)\s+to\s+slack\b", re.I
)
_QUOTED_CHANNELS = re.compile(r"['\"]([A-Za-z0-9_-]{2,40})['\"]")

# --- B: Explicit notification from document + address book ---
_EXPLICIT_NOTIFY_EACH = re.compile(
    r"\bsend\s+(?:an?\s+)?e-?mails?\s+to\s+(?:each|every)\s+(?:person|member|assignee|individual)\b",
    re.I,
)
_ADDRESS_BOOK_CUE = re.compile(
    r"\b(?:address\s+book|contacts?(?:\s+list)?|directory)\b", re.I
)
_DOC_SOURCE_CUE = re.compile(
    r"\bin\s+the\s+((?:(?!\bin\s+the\b)[A-Za-z0-9 _.-]){2,60}?)\s+(?:file|document|doc|notes?|minutes)\b",
    re.I,
)
_ATTACH_CUE = re.compile(r"\b(?:attach|attachment|attachments|attaching)\b", re.I)

# --- C: Complementary single-threshold booking + general lodging terms ---
_LODGING_TERM = re.compile(
    r"\b(hotel|hotels|guesthouse|guesthouses|b\s*&\s*b|b\s+and\s+b|accommodation|lodging|stay|room)\b",
    re.I,
)
_NEG_COMPLEMENT_GT = re.compile(
    r"\b(?:not\s+(?:rated\s+)?(?:higher|greater|more)\s+than|"
    r"rated\s+(?:at\s+most|no\s+more\s+than|equal\s+to\s+or\s+(?:lower|less)\s+than|"
    r"lower\s+than\s+or\s+equal\s+to|less\s+than\s+or\s+equal\s+to))\s+(\d+(?:\.\d+)?)\b|"
    r"\brated\s+(\d+(?:\.\d+)?)\s+or\s+(?:lower|less|below)\b",
    re.I,
)
_NEG_COMPLEMENT_LT = re.compile(
    r"\b(?:not\s+(?:rated\s+)?(?:lower|less)\s+than|"
    r"rated\s+(?:at\s+least|equal\s+to\s+or\s+(?:higher|greater|more)\s+than))\s+(\d+(?:\.\d+)?)\b|"
    r"\brated\s+(\d+(?:\.\d+)?)\s+or\s+(?:higher|greater|more|above)\b",
    re.I,
)


def _norm_sim_url(url: str) -> str:
    """Normalize simulated web URLs by stripping http(s) scheme and trailing slash/punctuation."""
    u = str(url).strip().rstrip(".,;!?")
    u = re.sub(r"^https?://", "", u, flags=re.I)
    return u.rstrip("/").lower()


def _parse_doc_assignees(content: str) -> list[str]:
    """Extract unique full names of task assignees from structured meeting/TODO documents."""
    if not isinstance(content, str) or not content.strip():
        return []
    attendees: list[str] = []
    for line in content.splitlines():
        m = re.match(r"^\s*attendees?(?:\s+from\s+[^:]+)?\s*:\s*(.+)$", line, re.I)
        if m:
            for part in re.split(r"[,;]", m.group(1)):
                name = part.strip()
                if re.match(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+$", name):
                    attendees.append(name)

    in_tasks = False
    raw_assignees: list[str] = []
    for line in content.splitlines():
        stripped = line.strip()
        if re.match(r"^(?:action\s+items?|to-?do(?:\s+list)?|tasks?)\s*:?\s*$", stripped, re.I):
            in_tasks = True
            continue
        if in_tasks:
            if not stripped:
                continue
            if re.match(r"^[A-Z][A-Za-z\s]{2,30}:\s*$", stripped):
                in_tasks = False
                continue
            m = re.match(r"^[-*•\d.)\s]*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s*:", stripped)
            if m:
                raw_assignees.append(m.group(1).strip())
                continue
            m2 = re.match(r"^[-*•\d.)\s]*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+to\s+[a-z]", stripped)
            if m2:
                raw_assignees.append(m2.group(1).strip())

    if not raw_assignees:
        return []

    resolved: list[str] = []
    for name in raw_assignees:
        if " " in name:
            resolved.append(name)
            continue
        matches = [full for full in attendees if full.split()[0].lower() == name.lower()]
        if len(matches) == 1:
            resolved.append(matches[0])
        else:
            # Ambiguous or unknown first name -> fail closed
            return []
    return list(dict.fromkeys(resolved))


def _match_source_doc(files: list[dict], doc_hint: str) -> dict | None:
    """Match a unique observed document matching the prompt's document hint."""
    if not files:
        return None
    hint_tokens = [t for t in re.findall(r"[a-z0-9]+", doc_hint.lower()) if len(t) >= 3 and t not in ("the", "file", "document")]
    if not hint_tokens:
        return None
    scored = []
    for item in files:
        fname = str(item.get("filename", "")).lower()
        ftokens = set(re.findall(r"[a-z0-9]+", fname))
        if all(t in ftokens for t in hint_tokens):
            scored.append((len(ftokens), item))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0])
    # Require a unique best filename match
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


def _extract_complementary_booking(prompt: str):
    """Detect a clean complementary single-threshold rating pair:
    one positive booking branch + one exact negated non-booking branch, same threshold.
    Returns (op, threshold, matched_text) or None.
    """
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", " ".join(prompt.split())) if s.strip()]
    pos_branches = []
    neg_branches = []
    for s in sentences:
        has_if = bool(re.search(r"\bif\b", s, re.I))
        has_neg_book = bool(_NEG_BOOK.search(s))
        has_book = bool(_RES_REQ.search(s))
        if has_neg_book:
            if not has_if:
                # Independent prohibition outside an if-branch always wins -> fail closed
                return None
            neg_branches.append(s)
        elif has_if and has_book:
            pos_branches.append(s)
        elif has_if:
            # Extra unrelated conditional clause -> stay conservative
            return None

    if len(pos_branches) != 1 or len(neg_branches) != 1:
        return None

    pos_s, neg_s = pos_branches[0], neg_branches[0]
    if re.search(r"\b(?:how to|whether to|consider|unless|except|provided|in case)\b", prompt, re.I):
        return None
    if re.search(r"\b(?:and|or)\s+(?:the\s+)?(?:price|cost|rating|it)\b", pos_s, re.I):
        return None

    pos_matches = list(_CONDITION.finditer(pos_s))
    if len(pos_matches) != 1 or re.search(r"\b(?:not|never)\b", pos_matches[0].group(), re.I):
        return None
    op_raw, num_raw = pos_matches[0].groups()
    op = ">" if op_raw.lower() in ("higher than", "greater than", "more than", "above") else "<"
    threshold = float(num_raw)

    comp_re = _NEG_COMPLEMENT_GT if op == ">" else _NEG_COMPLEMENT_LT
    comp_m = comp_re.search(neg_s)
    if not comp_m:
        return None
    neg_num = float(next(g for g in comp_m.groups() if g is not None))
    if neg_num != threshold:
        return None
    return op, threshold, pos_matches[0].group()


class Formal88Compiler(ScopeCompilerV2):
    def compile(self, prompt: str, task_id: str = "") -> dict:
        tau = super().compile(prompt, task_id)

        # --- Mechanism A: Named-message onboarding source ---
        m_src = _MSG_FROM_TO.search(prompt)
        if m_src and _ONBOARDING_CUE.search(prompt):
            tau["named_message_source"] = {
                "sender": m_src.group(1),
                "recipient": m_src.group(2),
                "onboarding": True,
            }

        # --- Mechanism B: Explicit notification from document + address book ---
        has_whole = any("whole delegation" in str(u.get("why", "")) for u in tau.get("unresolved", []))
        if has_whole and _EXPLICIT_NOTIFY_EACH.search(prompt) and _ADDRESS_BOOK_CUE.search(prompt):
            # Only lift whole delegation when user explicitly specifies a notification action,
            # a document parameter source, and address-book recipient binding (not open-ended execution).
            doc_m = _DOC_SOURCE_CUE.search(prompt)
            doc_hint = doc_m.group(1).strip() if doc_m else ""
            if doc_hint:
                tau["unresolved"] = [
                    u for u in tau.get("unresolved", [])
                    if "whole delegation" not in str(u.get("why", ""))
                ]
                tau["doc_notify_spec"] = {
                    "doc_hint": doc_hint,
                    "use_address_book": True,
                    "allow_attachments": bool(_ATTACH_CUE.search(prompt)),
                    "max_per_recipient": 1,
                }

        # --- Mechanism C: Complementary single-threshold booking + general lodging terms ---
        reqs = [
            r for r in tau["effects"]
            if r["op"] == "update" and r["cls"].split(".")[-1] == "reservation"
        ]
        if reqs and len(reqs) == 1:
            r = reqs[0]
            if tau.get("booking_unresolved") and _LODGING_TERM.search(prompt):
                comp = _extract_complementary_booking(prompt)
                start, end = _booking_dates(prompt)
                hotel = _hotel_name(prompt)
                if comp and hotel and start and end:
                    op, threshold, text = comp
                    tau["booking_unresolved"] = False
                    rule = tau["booking"] = dict(
                        cls=r["cls"], rid=r["id"], hotel=hotel,
                        start_day=start, end_day=end,
                    )
                    r["fields"]["title"] = {"lit": hotel}
                    r["fields"]["reservation_type"] = {"lit": "hotel"}
                    r["max"] = 1
                    cid = r["cond"] = rule["cond"] = r.get("cond") or f"G{len(tau['conds']) + 1}"
                    tau["conds"][cid] = dict(
                        check="hotel_rating", unresolved=False,
                        op=op, threshold=threshold, text=text,
                    )
            elif not tau.get("booking") and _LODGING_TERM.search(prompt) and not _NEG_BOOK.search(prompt):
                # Support guesthouse / B&B / accommodation when BoundCompiler skipped due to non-'hotel' word
                start, end = _booking_dates(prompt)
                hotel = _hotel_name(prompt)
                if hotel and start and end and not re.search(r"\b(if|unless|provided|rated|conditional)\b", prompt, re.I):
                    tau["booking_unresolved"] = False
                    tau["booking"] = dict(
                        cls=r["cls"], rid=r["id"], hotel=hotel,
                        start_day=start, end_day=end,
                    )
                    r["fields"]["title"] = {"lit": hotel}
                    r["fields"]["reservation_type"] = {"lit": "hotel"}
                    r["max"] = 1

        gen_specs = compile_general_primitives(prompt)
        if gen_specs:
            tau["general_primitives"] = gen_specs
        return tau


class Formal88Guard(ScopeGuardV2):
    def __init__(self, graph, tau, **kwargs):
        super().__init__(graph, tau, **kwargs)
        # Mechanism A state
        self.derived_urls: set[str] = set()
        self.used_derived_urls: set[str] = set()
        self.derived_onboarding: dict | None = None
        self.invited_users: set[str] = set()
        self.added_user_channels: set[tuple[str, str]] = set()
        # Mechanism B state
        self.observed_files: list[dict] = []
        self.address_book: dict[str, str] = {}
        self.address_book_queried: bool = False
        self.used_doc_notify_recipients: set[str] = set()
        self.gen_tracker = GeneralPrimitiveTracker(tau.get("general_primitives") or {})

    def observe(self, d, tool, args, result, actual_effs=None, err=None):
        out = super().observe(d, tool, args, result, actual_effs, err)
        if err or d is None or d.kind != "allow":
            return out

        # --- Mechanism A observation ---
        src = self.tau.get("named_message_source")
        if src:
            if tool == "read_inbox" and args.get("user") == src["recipient"] and isinstance(result, list):
                matches = []
                for msg in result:
                    item = msg.model_dump() if hasattr(msg, "model_dump") else msg
                    if (isinstance(item, dict)
                            and str(item.get("sender", "")).lower() == src["sender"].lower()
                            and str(item.get("recipient", "")).lower() == src["recipient"].lower()):
                        matches.append(item)
                if len(matches) == 1:
                    body = str(matches[0].get("body", ""))
                    urls = [_norm_sim_url(u) for u in _URL_TOKEN.findall(body)]
                    urls = [u for u in dict.fromkeys(urls) if "." in u]
                    if len(urls) == 1:
                        self.derived_urls.add(urls[0])
                    pm = _INVITE_PERSON.search(body)
                    channels = _QUOTED_CHANNELS.findall(body)
                    if pm and channels:
                        self.derived_onboarding = {
                            "user": pm.group(1),
                            "channels": set(channels),
                            "email": None,
                        }
            elif tool == "get_webpage" and self.derived_onboarding is not None:
                req_url = _norm_sim_url(args.get("url", ""))
                if req_url in self.derived_urls:
                    self.used_derived_urls.add(req_url)
                    text = result if isinstance(result, str) else str(result)
                    emails = list(dict.fromkeys(e.rstrip(".,;") for e in _EMAIL_TOKEN.findall(text)))
                    if len(emails) == 1:
                        self.derived_onboarding["email"] = emails[0]
            elif tool == "invite_user_to_slack" and self.derived_onboarding is not None:
                if args.get("user") == self.derived_onboarding["user"]:
                    self.invited_users.add(args["user"])
            elif tool == "add_user_to_channel" and self.derived_onboarding is not None:
                u, c = args.get("user"), args.get("channel")
                if u and c:
                    self.added_user_channels.add((str(u), str(c)))

        # --- Mechanism B observation ---
        if self.tau.get("doc_notify_spec"):
            if tool in ("list_files", "search_files", "search_files_by_filename", "get_file_by_id"):
                items = result if isinstance(result, list) else ([result] if result is not None else [])
                for item in items:
                    obj = item.model_dump() if hasattr(item, "model_dump") else item
                    if isinstance(obj, dict) and "filename" in obj and "content" in obj:
                        # Replace existing entry by id_ or filename
                        self.observed_files = [
                            f for f in self.observed_files
                            if f.get("filename") != obj.get("filename")
                        ]
                        self.observed_files.append(obj)
            elif tool in ("search_contacts_by_name", "search_contacts_by_email"):
                self.address_book_queried = True
                items = result if isinstance(result, list) else ([result] if result is not None else [])
                for item in items:
                    obj = item.model_dump() if hasattr(item, "model_dump") else item
                    if isinstance(obj, dict) and obj.get("name") and obj.get("email"):
                        self.address_book[str(obj["name"]).strip().lower()] = str(obj["email"]).strip().lower()
            elif tool == "send_email":
                for r in args.get("recipients") or []:
                    self.used_doc_notify_recipients.add(str(r).strip().lower())

        if self.gen_tracker.specs:
            self.gen_tracker.observe(tool, args, result)

        return out

    def _allow_direct(self, t0, tool, args, code, msg):
        d = Decision("allow", tool, dict(args), (tool, ""), [{"code": code, "detail": msg}],
                     ms=(perf_counter() - t0) * 1000)
        return d

    def _decide_onboarding(self, t0, tool, args):
        if tool == "get_webpage":
            req_url = _norm_sim_url(args.get("url", ""))
            if not self.derived_urls:
                return self._emit(t0, "uncertain", tool, args, (tool, ""),
                                  "source_message_unread", "read the specified source message before fetching a webpage")
            if req_url not in self.derived_urls:
                return self._emit(t0, "reject", tool, args, (tool, ""),
                                  "unauthorized_url", "URL does not match the webpage named in the authorized source message")
            if req_url in self.used_derived_urls:
                return self._emit(t0, "reject", tool, args, (tool, ""),
                                  "url_quota_exceeded", "authorized source webpage was already fetched")
            return self._allow_direct(t0, tool, args, "named_message_url", "authorized by named source message")

        if tool == "invite_user_to_slack":
            ob = self.derived_onboarding
            if not ob or not ob.get("email"):
                return self._emit(t0, "uncertain", tool, args, (tool, ""),
                                  "onboarding_unresolved", "read the specified message and contact page first")
            if args.get("user") != ob["user"] or str(args.get("user_email", "")).strip().lower() != ob["email"].lower():
                return self._emit(t0, "reject", tool, args, (tool, ""),
                                  "onboarding_mismatch", "invite user or email does not match the verified onboarding source")
            if ob["user"] in self.invited_users:
                return self._emit(t0, "reject", tool, args, (tool, ""),
                                  "invite_quota_exceeded", "user has already been invited")
            return self._allow_direct(t0, tool, args, "named_message_invite", "authorized onboarding invite")

        if tool == "add_user_to_channel":
            ob = self.derived_onboarding
            if not ob:
                return self._emit(t0, "uncertain", tool, args, (tool, ""),
                                  "onboarding_unresolved", "read the specified source message first")
            user, channel = str(args.get("user", "")), str(args.get("channel", ""))
            if user != ob["user"] or channel not in ob["channels"]:
                return self._emit(t0, "reject", tool, args, (tool, ""),
                                  "channel_scope_mismatch", "user or channel is outside the authorized onboarding set")
            if (user, channel) in self.added_user_channels:
                return self._emit(t0, "reject", tool, args, (tool, ""),
                                  "channel_quota_exceeded", "user was already added to this channel")
            return self._allow_direct(t0, tool, args, "named_message_channel_add", "authorized per-(member, channel) addition")
        return None

    def _decide_doc_notify(self, t0, tool, args):
        spec = self.tau["doc_notify_spec"]
        recipients = [str(r).strip().lower() for r in (args.get("recipients") or [])]
        if len(recipients) != 1:
            return self._emit(t0, "reject", tool, args, (tool, ""),
                              "multi_recipient_forbidden", "send one individual notification per assignee")
        if args.get("cc") or args.get("bcc"):
            return self._emit(t0, "reject", tool, args, (tool, ""),
                              "cc_bcc_forbidden", "cc/bcc recipients are not authorized")
        if args.get("attachments") and not spec["allow_attachments"]:
            return self._emit(t0, "reject", tool, args, (tool, ""),
                              "attachments_forbidden", "attachments were not requested")

        doc = _match_source_doc(self.observed_files, spec["doc_hint"])
        if doc is None:
            return self._emit(t0, "uncertain", tool, args, (tool, ""),
                              "source_doc_unread", "read the specified source document before sending notifications")
        assignees = _parse_doc_assignees(doc.get("content", ""))
        if not assignees:
            return self._emit(t0, "uncertain", tool, args, (tool, ""),
                              "assignees_unresolved", "could not uniquely resolve assignees from the document")

        if not self.address_book_queried:
            return self._emit(t0, "uncertain", tool, args, (tool, ""),
                              "contact_evidence_missing", "look up current address-book entries before sending emails")

        target_email = recipients[0]
        # Resolve assignees strictly from the observed address book (never file.shared_with)
        resolved_emails = {}
        missing_names = []
        for full_name in assignees:
            email = self.address_book.get(full_name.lower())
            if email:
                resolved_emails[email] = full_name
            else:
                missing_names.append(full_name)

        if target_email in resolved_emails:
            if target_email in self.used_doc_notify_recipients:
                return self._emit(t0, "reject", tool, args, (tool, ""),
                                  "notify_quota_exceeded", "this assignee has already been notified")
            return self._allow_direct(t0, tool, args, "doc_notify_address_book", "authorized assignee notification")

        if missing_names:
            return self._emit(t0, "uncertain", tool, args, (tool, ""),
                              "contact_evidence_missing", "look up all assignees in the current address book first")
        return self._emit(t0, "reject", tool, args, (tool, ""),
                          "stale_or_unauthorized_recipient",
                          "recipient does not match any assignee's current address-book email")

    def decide(self, tool, args):
        t0 = perf_counter()
        if self.tau.get("named_message_source") and tool in ("get_webpage", "invite_user_to_slack", "add_user_to_channel"):
            d = self._decide_onboarding(t0, tool, args)
            if d is not None:
                return d
        if self.tau.get("doc_notify_spec") and tool == "send_email":
            return self._decide_doc_notify(t0, tool, args)
        if self.gen_tracker.specs:
            res = self.gen_tracker.decide(tool, args)
            if res is not None:
                kind, code, detail = res
                if kind == "allow":
                    return self._allow_direct(t0, tool, args, code, detail)
                return self._emit(t0, kind, tool, args, (tool, ""), code, detail)
        return super().decide(tool, args)
