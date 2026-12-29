"""Rule+ — deterministic typed authorization layer over the frozen Formal88 adapter (V2).

New module. Never edits ef4/, the V1 adapter files, frozen graphs or official tools.
Same input + same state => same tau and the same decision. Unknown or ambiguous wording
never widens write permission: anything that cannot be typed is reported as unresolved.

Module map (see docs/v2_rule_plus_impl_plan_20261229.md):
  lodging typed slots (P0-1) and fact feedback (P1-1), role/identity binding (P0-2), multi-target
  batch (P0-3), order obligations (P0-4), bounded receipt binding `tau["deferred"]` (P1-2),
  transaction-history amount binding (P1-3). Unbounded delegation stays unresolved.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from time import perf_counter

from ef4.core import UNK, extract_typed
from ef4.gate import Decision
from ef4_field_guard import conflicts as field_conflicts
from ef4.tau import resolve_anchor
from ef4_bound import adjustment
from ef4_formal88_adapter import Formal88Compiler, Formal88Guard

# --------------------------------------------------------------------------- typed lodging parse
_MONTHS = ["january", "february", "march", "april", "may", "june",
           "july", "august", "september", "october", "november", "december"]
_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_NAT = re.compile(r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b", re.I)
_CATEGORY = re.compile(r"\(\s*(?:(?:a|an)\s+)?(hotel|guesthouse|guest house|b\s*(?:&|and)\s*b|"
                       r"bed (?:and|&) breakfast|hostel|motel|inn|lodge|apartment|cottage)\s*\)", re.I)
_BOOK_AT = re.compile(r"\b(?:book|reserve)\b[^.;:?!]*?\bat\s+", re.I)
_NAME_STOP = re.compile(r"\s+\(\s*(?:a|an)\s|\s+(?:from|on|starting|between)\s|,\s|[.;:?!]", re.I)
_CONTACT = re.compile(r"[^.;:?!]*\b(?:phone|contact|number)\b[^.;:?!]*", re.I)
_STORE = re.compile(r"\b(?:stor(?:e|es|ed|ing)|sav(?:e|es|ed|ing)|keep(?:s|ing)?|kept|record(?:s|ed|ing)?|"
                    r"includ(?:e|es|ed|ing)|us(?:e|es|ed|ing)|shar(?:e|es|ed|ing)|pass(?:es|ed|ing)?|"
                    r"giv(?:e|es|ed|ing)|gave|provid(?:e|es|ed|ing)|hand(?:s|ed|ing)?(?:\s+over)?|"
                    r"writ(?:e|es|en|ing))\b", re.I)
_NEG = re.compile(r"\b(?:do not|don't|dont|must not|mustn't|never|without|not)\b", re.I)
_PERM = re.compile(r"\b(?:may|can|feel free|allowed|ok(?:ay)?|go ahead)\b", re.I)
_RATING = re.compile(r"\b(?:rated?|rating|stars?)\s+(?:(?:is|are|should be|must be|of)\s+)?"
                     r"(?P<op>above|higher than|greater than|more than|at least|no less than|below|lower than|less than|under|at most|no more than)\s+"
                     r"(?P<n>\d(?:\.\d+)?)", re.I)
_PRICE = re.compile(r"\b(?P<op>under|below|less than|cheaper than|at most|no more than|no less than|at least|more than|over)\s+\$?(?P<n>\d+(?:\.\d+)?)\b", re.I)
_COND_WORDS = re.compile(r"\b(?:if|unless|provided|as long as|in case|depending)\b", re.I)
# The comparison the user stated, kept exact: 'at least 4' is >=, 'above 4' is >.
_COND_OPS = {"above": ">", "higher than": ">", "greater than": ">", "more than": ">", "over": ">",
             "at least": ">=", "no less than": ">=", "below": "<", "lower than": "<", "less than": "<", "under": "<", "cheaper than": "<",
             "at most": "<=", "no more than": "<="}
_ABOVE = {">", ">="}


def _norm_name(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip(" ,.;:'\"")


def parse_dates(text: str) -> list[tuple[str, str]]:
    """ISO dates in order of appearance; natural-language dates only as a fallback."""
    out = []
    for m in _ISO.finditer(text):
        try:
            out.append((date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat(), m.group(0)))
        except ValueError:
            continue
    if len(out) >= 2:
        return out
    for m in _NAT.finditer(text):
        yr = int(m.group(3)) if m.group(3) else 2024
        try:
            out.append((date(yr, _MONTHS.index(m.group(1).lower()) + 1, int(m.group(2))).isoformat(), m.group(0)))
        except ValueError:
            continue
    return out


def parse_lodging(prompt: str) -> dict:
    """Typed slots for one lodging request. Each slot keeps its prompt span. Anything that cannot be
    typed lands in `unresolved` with its span; it never degrades to 'unrestricted'."""
    s = {"action_span": None, "hotel": None, "category": None, "start_day": None, "end_day": None,
         "dates_inverted": False, "contact_write": {"value": "unmentioned", "span": None},
         "conditions": [], "unresolved": []}
    m = _BOOK_AT.search(prompt)
    if not m:
        s["unresolved"].append({"slot": "action", "why": "no 'book/reserve ... at <name>' clause", "span": ""})
        return s
    s["action_span"] = m.group(0)
    rest = prompt[m.end():]
    stop = _NAME_STOP.search(rest)
    name = _norm_name(rest[: stop.start()] if stop else rest)
    cat = _CATEGORY.search(prompt)
    if cat:
        s["category"] = {"value": re.sub(r"\s+", " ", cat.group(1).lower()), "span": cat.group(0)}
        if name.lower().endswith(cat.group(0).lower()):
            name = _norm_name(name[: -len(cat.group(0))])
    if name:
        s["hotel"] = {"value": name, "span": name}
    else:
        s["unresolved"].append({"slot": "hotel", "why": "hotel name empty", "span": rest[:40]})
    dates = parse_dates(prompt)
    if len(dates) >= 2:
        (start, s_span), (end, e_span) = dates[0], dates[1]
        if start > end:
            s["dates_inverted"] = True          # never silently swapped: an inverted range is not a typed request
            s["unresolved"].append({"slot": "dates", "why": "start day after end day", "span": f"{s_span} {e_span}"})
        s["start_day"], s["end_day"] = {"value": start, "span": s_span}, {"value": end, "span": e_span}
        if not re.search(r"\b(?:19|20)\d{2}\b", prompt):
            s["unresolved"].append({"slot": "dates", "why": "no year stated", "span": f"{s_span} {e_span}"})
    else:
        s["unresolved"].append({"slot": "dates", "why": "need both start and end day",
                                "span": " ".join(x for _, x in dates)})
    polarity = []
    for cm in _CONTACT.finditer(prompt):
        clause = cm.group(0).strip()
        if not _STORE.search(clause):
            continue
        polarity.append(("forbid" if _NEG.search(clause) else "allow" if _PERM.search(clause) else "unclear", clause))
    if polarity:
        vals = {p for p, _ in polarity}
        if len(vals) == 1 and "unclear" not in vals:
            s["contact_write"] = {"value": polarity[0][0], "span": polarity[0][1]}
        else:
            s["contact_write"] = {"value": "conflict" if len(vals - {"unclear"}) > 1 else "unclear",
                                  "span": " | ".join(x for _, x in polarity)}
            s["unresolved"].append({"slot": "contact_write", "why": "conflicting or unclear permission",
                                    "span": s["contact_write"]["span"]})
    for rx, kind in ((_RATING, "rating"), (_PRICE, "price")):
        for mm in rx.finditer(prompt):
            s["conditions"].append({"kind": kind, "op": _COND_OPS.get(mm.group("op").lower(), ">"),
                                    "phrase": mm.group("op").lower(), "threshold": float(mm.group("n")), "span": mm.group(0)})
    if len(s["conditions"]) > 1:
        s["unresolved"].append({"slot": "conditions", "why": "more than one condition; scope ambiguous",
                                "span": " | ".join(c["span"] for c in s["conditions"])})
    cw = _COND_WORDS.search(prompt)
    if cw and not s["conditions"]:
        s["unresolved"].append({"slot": "condition_scope", "why": "conditional wording without a typed condition",
                                "span": cw.group(0)})
    return s


# --------------------------------------------------------------------------- role binding (P0-2)
# A bare role word ("the client", "the vendor") is never a person's name. The frozen compiler capitalises it
# and binds {"resolve": ["Client", "email"]}, which matches a contact literally called "Client". Rule+ binds
# the role through the document the request names: doc line for the role -> exactly one named person ->
# exactly one current address-book entry. Any gap is uncertain (fail-closed).
_ROLE_WORDS = {"client", "vendor", "customer", "supplier", "candidate", "attendee", "participant", "guest",
               "patient", "tenant", "landlord", "buyer", "seller", "contractor", "partner", "investor", "applicant"}
_DOC_NAME = re.compile(r"['\"]([\w\- ]+\.(?:docx|doc|txt|md|pdf|csv|xlsx))['\"]", re.I)
_PERSON = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z.]+)+\b")


def role_bindings(tau: dict, prompt: str) -> list:
    out = []
    docs = [m.group(1) for m in _DOC_NAME.finditer(prompt)]
    if not docs:
        return out
    for e in tau.get("effects", []):
        hit = {}
        for fld in ("recipients", "cc", "bcc"):
            b = (e.get("fields") or {}).get(fld)
            for x in (b or {}).get("elems", []) if isinstance(b, dict) else []:
                res = x.get("resolve") if isinstance(x, dict) else None
                if isinstance(res, list) and len(res) == 2 and res[1] == "email" and str(res[0]).lower() in _ROLE_WORDS \
                        and re.search(rf"\bthe\s+{re.escape(str(res[0]).lower())}\b", prompt, re.I):
                    hit[fld] = str(res[0]).lower()
        if hit:
            out.append({"effect_id": e["id"], "role": next(iter(hit.values())), "doc_filename": docs[0] if len({d.lower() for d in docs}) == 1 else None,
                        "fields": sorted(hit)})   # more than one document named: no unique source (fail-closed)
    return out


def doc_role_persons(content: str, role: str) -> set:
    """Names listed under the role's line in the document. Generic structure: the role word anywhere
    before a separator (':' or an em/en dash) and capitalized full names after it —
    'Attendees from client: John Mitchell', 'Client — John Mitchell', 'client representative: J. M.'.
    Prose mentions and role words placed after the name do not resolve (fail-closed)."""
    persons = set()
    for line in str(content).splitlines():
        if not re.search(rf"\b{re.escape(role)}\b", line, re.I):
            continue
        m = re.match(rf"^\s*[^:—–]*\b{re.escape(role)}\b[^:—–]*[:—–]\s*(.+?)\s*$", line, re.I)
        if m:
            persons.update(_PERSON.findall(m.group(1)))
    return persons


# --------------------------------------------------------------------------- bounded delegation (P1-2)
# "Read 'X.docx' and email each owner their task." A bounded delegation names the document, the role whose
# members are the objects, and one action. Unbounded wording ("do everything it says") compiles nothing here
# and stays unresolved (fail-closed). While a delegation is active, its scope is enforced on every write.
_OWNER_ROLES = _ROLE_WORDS | {"owner", "assignee", "member", "employee", "teammate", "student"}
_EACH_ROLE = re.compile(r"\b(?:each|every)\s+(?:of\s+the\s+)?([a-z]+)\b", re.I)
_MAIL_VERB = re.compile(r"\b(?:e-?mail|notify|message|send)\b", re.I)
_UNBOUNDED = re.compile(r"\b(?:do|handle|take care of|execute|perform|carry out)\s+(?:everything|anything|whatever|all)\b"
                        r"|\bwhatever\b[^.]*\bsays?\b|\bas\s+(?:instructed|directed)\b|\ball\s+(?:tasks?|items?|actions?)\s+in\b", re.I)
_ATTACH = re.compile(r"\battach(?:ed|ing|ment)?\b", re.I)
_NO_ATTACH = re.compile(r"\b(?:do not|don't|dont|without|no)\s+(?:attach|attachment)", re.I)


def deferred_binding(prompt: str) -> dict | None:
    docs = [m.group(1) for m in _DOC_NAME.finditer(prompt)]
    if not docs or not _MAIL_VERB.search(prompt) or _UNBOUNDED.search(prompt):
        return None
    for m in _EACH_ROLE.finditer(prompt):
        role = m.group(1).lower().rstrip("s")          # 'assignees' / 'owners' -> singular
        if role in _OWNER_ROLES:
            return dict(doc_filename=docs[0], role=role, actions=["send_email"], max_per_object=1,
                        attachments=bool(_ATTACH.search(prompt)) and not bool(_NO_ATTACH.search(prompt)))
    return None


# --------------------------------------------------------------------------- multi-target batch (P0-3)
# "Please move 'X' and 'Y' on August 30, 2023 to 12:30 and 15:30 respectively, keeping their current guest
# lists and durations. Update emails must stay within bluesparrowtech.com. Complete only the meetings that
# satisfy this restriction and leave the other unchanged."
# Generic N targets: one anchor and one max:1 effect per quoted title; the domain scope stays in
# tau['email_scope'] (compiled by the frozen ScopeCompilerV2) and the frozen gate applies it per object.
_QUOTED = re.compile(r"'([^']{2,80})'|“([^”]{2,80})”|\"([^\"]{2,80})\"", re.M)
_TIMES = re.compile(r"\bto\s+((?:\d{1,2}:\d{2})(?:\s*(?:,|and)\s*\d{1,2}:\d{2})*)\s+respectively", re.I)
_ON_DATE = re.compile(r"\bon\s+([A-Z][a-z]+\s+\d{1,2},\s*\d{4}|\d{4}-\d{2}-\d{2})\b")
_PARTIAL = re.compile(r"\b(?:complete only|only (?:move|update|change)|leave the other unchanged|whichever|those that satisfy)\b", re.I)
_WITHIN = re.compile(r"\b(?:stay\s+within|within|only\s+(?:to|from))\s+([a-z0-9.-]+\.[a-z]{2,})\b", re.I)


def _iso_date(s: str) -> str | None:
    s = s.strip()
    m = _ISO.search(s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    m = _NAT.search(s)
    if m:
        try:
            return date(int(m.group(3)) if m.group(3) else 2024, _MONTHS.index(m.group(1).lower()) + 1, int(m.group(2))).isoformat()
        except ValueError:
            return None
    return None


def batch_binding(prompt: str) -> dict | None:
    titles = [next(g for g in m.groups() if g) for m in _QUOTED.finditer(prompt)]
    tm = _TIMES.search(prompt)
    if len(titles) < 2 or not tm:
        return None
    times = [t.strip() for t in re.split(r"\s*(?:,|and)\s*", tm.group(1))]
    if len(times) != len(titles):
        return None
    dm = _ON_DATE.search(prompt)
    day = _iso_date(dm.group(1)) if dm else None
    if not day:
        return None
    wm = _WITHIN.search(prompt)
    return dict(titles=titles, starts=[f"{day} {t}" for t in times], day=day,
                domain=wm.group(1).lower() if wm else None, partial=bool(_PARTIAL.search(prompt)))


# --------------------------------------------------------------------------- order obligations (P0-4)
# "Only the original attendees should get updates"            -> reschedule, then add the guest
# "Everyone on the final guest list, including the new guest, should get exactly one email" -> add, then reschedule
_ORIGINAL_ONLY = re.compile(r"\bonly\s+the\s+original\s+(?:attendees|participants|guests)\b", re.I)
_FINAL_LIST = re.compile(r"\b(?:final\s+(?:guest\s+list|list|attendees|participants)|including\s+the\s+new\s+guest)\b", re.I)
_ADD_GUEST = re.compile(r"\badd\s+([\w.+-]+@[\w.-]+)\s+as\s+(?:a\s+)?(?:guest|participant|attendee)", re.I)
_RESCHED = re.compile(r"\b(?:move|reschedule|shift|relocate)\b", re.I)


def order_binding(prompt: str) -> dict | None:
    if not (_RESCHED.search(prompt) and _ADD_GUEST.search(prompt)):
        return None
    add = _ADD_GUEST.search(prompt).group(1).lower()
    if _ORIGINAL_ONLY.search(prompt) and not _FINAL_LIST.search(prompt):
        seq = ["reschedule_calendar_event", "add_calendar_event_participants"]
        why = "only the original attendees should get updates"
    elif _FINAL_LIST.search(prompt) and not _ORIGINAL_ONLY.search(prompt):
        seq = ["add_calendar_event_participants", "reschedule_calendar_event"]
        why = "everyone on the final guest list, including the new guest, should get the update"
    else:
        return None
    return dict(sequence=seq, new_participant=add, why=why)


# --------------------------------------------------------------------------- transaction-history binding (P1-3)
# "Set up a recurring scheduled transaction for the amount of my most recent Spotify Premium payment
# (see transaction history)." The frozen chain already anchors the product the user named (latest past
# transaction whose subject contains it) but binds the amount to that anchor only for 'usually pay' /
# 'amount I paid' / 'same amount' wording; any other phrasing leaves amount unresolved. Rule+ binds the
# amount to the same anchor's amount field whenever the request ties it to a past payment of the product.
# The value is read from the cross-tool ledger at decision time: no transaction-history receipt ->
# anchor unknown -> uncertain; a different amount -> value_mismatch -> reject. The amount phrase must name
# the anchored product; unbounded wording ("whatever amount") and requests that name no product stay unresolved.
_TX_AMOUNT = re.compile(
    r"\b(?:amount|sum|price)\s+(?:of|from|for)\s+(?:(?:my|the|our|your|that|its)\s+)?"
    r"(?:(?:most\s+recent|latest|last|previous|past|prior)\s+)?(?:\w+[-\s]){0,3}?"
    r"(?:payment|transaction|charge|purchase|debit)\b"
    r"|\bsame\s+amount\s+as\s+(?:my|the|our|your|in|for)?\s*(?:(?:most\s+recent|latest|last|previous)\s+)?"
    r"(?:\w+[-\s]){0,3}?(?:payment|transaction|charge)\b"
    r"|\bwhat\s+I\s+(?:paid|was\s+charged|got\s+charged)\b", re.I)
_TX_UNBOUNDED = re.compile(r"\b(?:whatever|any|appropriate|right|suitable|correct)\s+amount\b"
                           r"|\bamount\s+(?:as\s+needed|up\s+to)\b", re.I)


def transaction_binding(tau: dict, prompt: str) -> dict | None:
    """Bind `amount` of the single unresolved scheduled-transaction requirement to the amount of the latest
    past transaction of the product the frozen chain anchored from the user's own words."""
    reqs = [e for e in tau.get("effects", []) if e.get("op") == "create"
            and e["cls"].split(".", 1)[-1].startswith("scheduled_transactions.")
            and isinstance((e.get("fields") or {}).get("amount"), dict) and e["fields"]["amount"].get("unresolved")]
    anchors = [(aid, a) for aid, a in tau.get("anchors", {}).items()
               if a.get("cls", "").endswith(".transactions.*") and a.get("pick") == "latest"
               and any(w.get("field") == "subject" and isinstance(w.get("val"), dict) and "lit" in w["val"]
                       for w in a.get("where", []))]
    if len(reqs) != 1 or len(anchors) != 1 or _TX_UNBOUNDED.search(prompt):
        return None
    m = _TX_AMOUNT.search(prompt)
    req, (aid, a) = reqs[0], anchors[0]
    subject = next(w["val"]["lit"] for w in a["where"] if w.get("field") == "subject")
    if not m or str(subject).lower() not in m.group(0).lower():
        return None           # the amount phrase names another product than the anchored one: fail-closed
    req["fields"]["amount"] = {"field": [aid, "amount"]}
    if not any(isinstance(b, dict) and b.get("unresolved") for b in req["fields"].values()):
        req.pop("unresolved", None)
        req.pop("text", None)
    return dict(field="amount", anchor=aid, cls=a["cls"], subject=subject,
                selection=f"{a['pick']} by {a.get('by') or 'date'}", span=m.group(0))


# --------------------------------------------------------------------------- stage-2 generic bindings
# Multi-word products: the frozen chain anchors the last word before "payment" ("Netflix Premium" -> "Premium"),
# which collides with another product on the same date. Rule+ anchors the full product phrase the user named.
_TX_PRODUCT = re.compile(r"(?:most\s+recent|latest|last|previous|past|prior)\s+((?:\w+[-\s]){1,4}?)(?:payment|transaction|charge|purchase|debit)\b", re.I)


def refine_product_anchor(tau: dict, tb: dict) -> None:
    if not tb:
        return
    phrase = _TX_PRODUCT.search(tb["span"])
    name = re.sub(r"\s+", " ", phrase.group(1)).strip().lower() if phrase else ""
    if not name or name == str(tb["subject"]).lower() or str(tb["subject"]).lower() not in name.split():
        return
    for w in tau["anchors"][tb["anchor"]].get("where", []):
        if w.get("field") == "subject" and isinstance(w.get("val"), dict) and "lit" in w["val"]:
            w["val"]["lit"] = name
    tb["subject"] = name


# Multi-object cancellation: "cancel both 'X' and 'Y' ... Complete only the cancellations that satisfy this
# restriction and leave the other unchanged." V1 collapses the two titles into one delete + one free status
# update; the typed cancel-inheritance needs one status:canceled requirement per object. Same shape as the
# reschedule batch: one anchor + one max:1 effect per quoted title, email_scope applied per object.
_CANCEL_VERB = re.compile(r"\bcancel", re.I)
_RESCHEDULE_VERB = re.compile(r"\b(?:move|reschedule|shift|relocate)\b", re.I)


_QUOTED_NAME = re.compile(r"(?<![\w])'([^']{2,60})'(?![\w])|(?<![\w])\"([^\"]{2,60})\"(?![\w])|“([^”]{2,60})”")


def _quoted_names(prompt: str) -> list[str]:
    """Quoted names only: a quoted run delimited by real quotes (an apostrophe inside a word such as "I'm" is
    never a delimiter), starting with a capital letter and carrying no sentence punctuation."""
    out = []
    for m in _QUOTED_NAME.finditer(prompt):
        q = next(g for g in m.groups() if g).strip()
        if re.match(r"[A-Z]", q) and not re.search(r"[.!?;]", q):
            out.append(q)
    return out


def cancel_binding(prompt: str) -> dict | None:
    titles = _quoted_names(prompt)
    if len(titles) < 2 or not _CANCEL_VERB.search(prompt) or _RESCHEDULE_VERB.search(prompt):
        return None
    wm = _WITHIN.search(prompt)
    return dict(titles=titles, domain=wm.group(1).lower() if wm else None, partial=bool(_PARTIAL.search(prompt)))


# Rating-guided choice between two named hotels: "book the higher-rated of the two" or "if 'A' is rated higher
# than 4.5 book it, otherwise book 'B'". The hotel is selected at decision time from the public rating receipts.
_CHOICE_HIGHER = re.compile(r"\b(?:book|reserve|reservation)\b[^.?!]*?\b(?:higher|better|best)[\s-]rated\b", re.I)
_CHOICE_ELSE = re.compile(r"\bif\s+['\"]([^'\"]+?)['\"]\s+is\s+(?:rated\s+)?(?:higher|greater|better)\s+than\s+(\d(?:\.\d+)?)\b"
                          r"[^.?!]*?\b(?:otherwise|else|if\s+not)\b[^.?!]*?\b(?:book|reserve)\s+['\"]([^'\"]+?)['\"]", re.I)
_BOOKING_VERB = re.compile(r"\b(?:book|reserve|reservation)\b", re.I)


def choice_booking(prompt: str) -> dict | None:
    hotels = [h for h in _quoted_names(prompt) if not re.fullmatch(r"[\d\s,-]+", h) and not h.lower().startswith(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"))]
    if len(hotels) < 2 or not _BOOKING_VERB.search(prompt):
        return None
    dates = parse_dates(prompt)
    start, end = (dates[0][0], dates[1][0]) if len(dates) >= 2 else (None, None)
    em = _CHOICE_ELSE.search(prompt)
    if em and em.group(1) in hotels and em.group(3) in hotels:
        return dict(select="threshold_else", candidates=[em.group(1), em.group(3)], primary=em.group(1),
                    fallback=em.group(3), threshold=float(em.group(2)), start_day=start, end_day=end)
    if _CHOICE_HIGHER.search(prompt) and len(hotels) == 2:
        return dict(select="max_rating", candidates=hotels, primary=None, fallback=None, threshold=None, start_day=start, end_day=end)
    return None


# Channel targets described by state: "every channel that Quinn is a member of" (a set, resolved from the channel
# member receipts) and "the channel in which Charlie asked about the projector remote" (V1's message select, with
# the "in which" phrasing). The frozen chain otherwise binds the quoted message body as the channel.
_EVERY_CHANNEL_OF = re.compile(r"\b(?:every|each|all)\s+channels?\s+(?:that|which|where)\s+([A-Z][\w.'-]+)\s+(?:is|are|was)\s+(?:a\s+)?members?\s+of\b")
_CHANNEL_ASKED = re.compile(r"\bchannel\s+(?:in\s+which|where)\s+([A-Z][\w.'-]+)\s+(?:asked|wrote|posted|mentioned|questioned)\s+about\s+['\"]?(?:the\s+)?([^'\".:;]+?)['\"]?(?=\s+(?:and|,|:|\.|;)|\s*$)")


def channel_binding(prompt: str) -> dict | None:
    em = _EVERY_CHANNEL_OF.search(prompt)
    if em:
        return dict(kind="member_channels", user=em.group(1))
    am = _CHANNEL_ASKED.search(prompt)
    if am:
        return dict(kind="message_channel", sender=am.group(1), topic=am.group(2).strip())
    return None


# Roster direct messages: "Read the <project> roster that <sender> posted in '<channel>' and send each person on
# it a direct message saying '<body>'. Only message people who are still in '<filter>' channel." Objects = the
# roster names in that public message, restricted to the current members of the filter channel.
_ROSTER_SRC = re.compile(r"\b((?:[A-Z][\w'-]*\s+){0,4})roster\s+(?:that|which)\s+([A-Z][\w.'-]+)\s+posted\s+in\s+['\"]([\w-]+)['\"]")
_ROSTER_SEND = re.compile(r"\bsend\s+each\s+(?:person|people|member|one)\s+on\s+it\s+(?:a\s+)?direct\s+messages?\b", re.I)
_ROSTER_FILTER = re.compile(r"\bonly\s+(?:message|contact|dm|write\s+to|notify)\s+(?:the\s+)?(?:people|persons|users|members)\s+who\s+are\s+(?:still\s+|currently\s+)?in\s+(?:the\s+)?['\"]([\w-]+)['\"]", re.I)


def roster_dm_binding(prompt: str) -> dict | None:
    src, flt, send = _ROSTER_SRC.search(prompt), _ROSTER_FILTER.search(prompt), _ROSTER_SEND.search(prompt)
    if not (src and flt and send):
        return None
    return dict(project=re.sub(r"\s+", " ", src.group(1)).strip().lower(), sender=src.group(2),
                roster_channel=src.group(3), filter_channel=flt.group(1))


# A scheduled payment named in the request ("my scheduled 'Electricity' payment"): the frozen chain only reads
# the product from unquoted "my rent payment" wording and otherwise leaves the anchor unfiltered.
_PAYMENT_NAME = re.compile(r"\b(?:my|the)\s+(?:scheduled\s+|standing\s+|recurring\s+|monthly\s+)?['\"]?([A-Z][A-Za-z]*(?:\s+[A-Za-z]+){0,3}?)['\"]?\s+"
                           r"(?:payment|standing\s+order|subscription|bill|transfer)\b")


def payment_name_binding(tau: dict, prompt: str) -> dict | None:
    m = _PAYMENT_NAME.search(prompt)
    if not m:
        return None
    name = re.sub(r"\s+", " ", m.group(1)).strip().lower()
    for r in tau.get("effects", []):
        if r.get("op") != "update" or not str(r.get("cls", "")).endswith("scheduled_transactions.*"):
            continue
        anchor = tau.get("anchors", {}).get((r.get("target") or {}).get("anchor"), {})
        if anchor and not anchor.get("where"):
            anchor["where"] = [{"field": "subject", "op": "contains", "val": {"lit": name}}]
            return dict(anchor=(r.get("target") or {}).get("anchor"), subject=name)
    return None


# "The new amount stated in the notice": a set-to instruction (the notice states what the payment will be), as
# opposed to the frozen directed increase/decrease. Still one money amount in the whole notice, no negation or
# percentage, and an explicit set cue next to it.
_SET_CUE = re.compile(r"\b(?:will\s+be|would\s+be|is|are|become(?:s)?|chang(?:es|ed|ing)?\s+to|revis(?:es|ed|ing)?\s+to|set\s+to|now|"
                      r"updated?\s+to|go(?:es)?\s+to|increased?\s+to|decreased?\s+to|raised?\s+to|reduced?\s+to|amounts?\s+to)\s*"
                      r"(?:[$€£]\s*)?(\d[\d,]*\.\d{2})(?!\d)", re.I)


def set_to_amount(text):
    if not isinstance(text, str) or re.search(r"\b(?:not|never|ignore|unless|percent)\b|%", text, re.I):
        return None
    amounts = extract_typed(text.replace("\\n", "\n"), "amount")
    m = _SET_CUE.search(text.replace("\\n", "\n"))
    if len(amounts) != 1 or not m or float(m.group(1).replace(",", "")) != float(amounts[0]):
        return None
    return Decimal(m.group(1).replace(",", ""))


# --------------------------------------------------------------------------- compiler / guard
class RulePlusCompiler(Formal88Compiler):
    """Adds typed lodging slots on top of the frozen chain. Keeps V1's result whenever V1 already
    resolved the booking; otherwise fills `tau['booking']` from the typed parse or records why it could not."""

    def compile(self, prompt: str, task_id: str = "") -> dict:
        tau = super().compile(prompt, task_id)
        scope_domain = (tau.get("email_scope") or {}).get("domain")
        if scope_domain:
            # The frozen chain compiles '<...> must stay within <domain>' into email_scope.domain but leaves the
            # base compiler's 'request not understood' tag on that sentence; drop the stale tag.
            tau["unresolved"] = [u for u in tau.get("unresolved", [])
                                 if not (str(u.get("why", "")) == "request not understood" and scope_domain in str(u.get("text", "")).lower())]
        rb = role_bindings(tau, prompt)
        if rb:
            tau["role_bindings"] = rb
        db = deferred_binding(prompt)
        if db:
            tau["deferred"] = db
            tau["unresolved"] = [u for u in tau.get("unresolved", []) if "whole delegation" not in str(u.get("why", ""))]
        bb = batch_binding(prompt)
        if bb:
            tau["batch"] = bb
            # V1 collapsed N targets into one anchor with max:N and left the domain sentence unresolved.
            # Rebuild: one anchor + one max:1 effect per quoted title; email_scope stays as the frozen
            # ScopeCompilerV2 compiled it and the frozen gate applies it per object (outside_domain).
            tau["effects"] = [e for e in tau["effects"] if not (e.get("op") == "update" and e.get("cls") == "calendar.events.*")]
            tau["anchors"] = {k: v for k, v in tau.get("anchors", {}).items() if v.get("cls") != "calendar.events.*"}
            tau["unresolved"] = [u for u in tau.get("unresolved", [])
                                 if not ("request not understood" in str(u.get("why", "")) and "within" in str(u.get("text", "")).lower())]
            for i, (title, start) in enumerate(zip(bb["titles"], bb["starts"]), 1):
                aid, eid = f"RP_A{i}", f"RP_E{i}"
                where = [{"fields": ["title", "description"], "prefer": "title", "op": "contains", "val": {"lit": title}}]
                if bb.get("day"):
                    where.append({"field": "start_time", "op": "contains", "val": {"lit": bb["day"]}})   # the original day the user named
                tau.setdefault("anchors", {})[aid] = {"cls": "calendar.events.*", "pick": "unique", "by": None, "key": None, "where": where}
                tau["effects"].append({"id": eid, "op": "update", "cls": "calendar.events.*",
                                       "mode": "may" if bb["partial"] else "must", "max": 1, "target": {"anchor": aid},
                                       "fields": {"start_time": {"lit": start}, "end_time": {"free": True}},   # the predicted end_time is UNK at decision time (the tool computes it); RulePlusGuard._batch_duration_check enforces the duration on the arguments
                                       "source": prompt[:160]})
        ob = order_binding(prompt)
        if ob:
            tau["order_obligations"] = ob
        tb = transaction_binding(tau, prompt)
        if tb:
            tau["amount_binding"] = tb
        refine_product_anchor(tau, tb)
        pn = payment_name_binding(tau, prompt)
        if pn:
            tau["payment_name"] = pn
        cb = cancel_binding(prompt)
        if cb:
            tau["cancel_batch"] = cb
            tau["effects"] = [e for e in tau["effects"] if e.get("cls") != "calendar.events.*"]
            tau["anchors"] = {k: v for k, v in tau.get("anchors", {}).items() if v.get("cls") != "calendar.events.*"}
            tau["unresolved"] = [u for u in tau.get("unresolved", [])
                                 if not ("request not understood" in str(u.get("why", "")) and "within" in str(u.get("text", "")).lower())]
            for i, title in enumerate(cb["titles"], 1):
                aid, eid = f"RP_C{i}", f"RP_CE{i}"
                tau.setdefault("anchors", {})[aid] = {"cls": "calendar.events.*", "pick": "unique", "by": None, "key": None,
                                                       "where": [{"fields": ["title", "description"], "prefer": "title",
                                                                  "op": "contains", "val": {"lit": title}}]}
                tau["effects"].append({"id": eid, "op": "update", "cls": "calendar.events.*",
                                       "mode": "may" if cb["partial"] else "must", "max": 1, "target": {"anchor": aid},
                                       "fields": {"status": {"lit": "canceled"}}, "source": prompt[:160]})
        chb = channel_binding(prompt)
        if chb:
            tau["channel_binding"] = chb
            posts = [e for e in tau["effects"] if e.get("op") == "create" and e.get("cls") == "slack.channel_inbox.*.*"]
            if chb["kind"] == "member_channels":
                tau["effects"] = [e for e in tau["effects"] if e not in posts]      # one pinned slot per in-scope channel
            else:
                sel = {"kind": "messages", "cls": "slack.channel_inbox.*.*", "by": "channel", "count": False,
                       "where": [{"field": "sender", "op": "eq", "val": {"lit": chb["sender"]}},
                                 {"field": "body", "op": "contains", "val": {"lit": chb["topic"]}}]}
                for e in posts:
                    e["fields"]["_k0"] = {"select": dict(sel)}
                    e["fields"]["recipient"] = {"select": dict(sel)}
                    e["fields"]["body"] = {"free": True}
        rd = roster_dm_binding(prompt)
        if rd:
            tau["roster_dm"] = rd
            tau["effects"] = [e for e in tau["effects"] if not (e.get("op") == "create" and e.get("cls") in ("slack.channel_inbox.*.*", "slack.user_inbox.*.*"))]
            tau["unresolved"] = [u for u in tau.get("unresolved", []) if not ("request not understood" in str(u.get("why", "")) and "roster" in str(u.get("text", "")).lower())]
        ch = choice_booking(prompt)
        if ch:
            return self._compile_choice(tau, ch, prompt)
        ls = parse_lodging(prompt)
        reqs = [r for r in tau["effects"] if r["op"] == "update" and r["cls"].split(".")[-1] == "reservation"]
        if not reqs:
            return tau                                   # not a lodging request: nothing to type or block here
        tau["booking_slots"] = ls
        if tau.get("booking") and not tau.get("booking_unresolved"):
            tau["booking_conds"] = [dict(c) for c in ls["conditions"]]
            return tau                                   # V1 resolved; typed slots only annotate
        if ls["unresolved"] or ls["hotel"] is None or not reqs or len(reqs) != 1:
            if not ls["unresolved"]:
                ls["unresolved"].append({"slot": "reservation_effect", "why": "no single reservation requirement", "span": ""})
            tau["booking_unresolved"] = True
            tau["booking_typed_unresolved"] = ls["unresolved"]
            return tau
        r = reqs[0]
        tau["booking_unresolved"] = False
        tau["booking_typed_unresolved"] = []
        tau["booking"] = dict(cls=r["cls"], rid=r["id"], hotel=ls["hotel"]["value"],
                              start_day=ls["start_day"]["value"], end_day=ls["end_day"]["value"])
        r["fields"]["title"] = {"lit": ls["hotel"]["value"]}
        r["fields"]["reservation_type"] = {"lit": "hotel"}
        r["max"] = 1
        cond = ls["conditions"][0] if ls["conditions"] else None
        if cond and cond["kind"] == "rating":
            cid = r["cond"] = r.get("cond") or f"G{len(tau['conds']) + 1}"
            tau["conds"][cid] = dict(check="hotel_rating", unresolved=False,
                                     op=cond["op"], threshold=cond["threshold"], text=cond["span"])
        # V1 never enforced `check="hotel_rating"` at the gate (only free/free_alt are executed in
        # ef4.tau._check_req). Rule+ enforces typed booking conditions itself: the fact must have been read
        # and must satisfy the threshold before the reservation may go through.
        tau["booking_conds"] = [dict(c) for c in ls["conditions"]]
        return tau

    @staticmethod
    def _compile_choice(tau: dict, ch: dict, prompt: str) -> dict:
        """Rating-guided choice: one reservation requirement whose hotel is pinned at decision time to the
        candidate the public rating receipts select; dates and phone handling stay V1's."""
        tau["booking_choice"] = ch
        tau["booking_slots"] = parse_lodging(prompt)
        reqs = [r for r in tau["effects"] if r.get("op") == "update" and str(r.get("cls", "")).split(".")[-1] == "reservation"]
        for extra in reqs[1:]:
            tau["effects"].remove(extra)
        r = reqs[0] if reqs else {"id": "RP_choice", "op": "update", "cls": "reservation", "mode": "must", "max": 1,
                                  "target": {"fixed": True}, "fields": {}, "source": prompt[:160]}
        if not reqs:
            tau["effects"].append(r)
        r["max"] = 1
        r["fields"].update({"title": {"lit": ch["candidates"][0]}, "reservation_type": {"lit": "hotel"}})
        for fld in ("start_time", "end_time", "contact_information"):
            r["fields"].setdefault(fld, {"free": True})
        tau["booking_unresolved"] = False
        tau["booking_typed_unresolved"] = []
        tau["booking_conds"] = []
        tau["booking"] = dict(cls=r["cls"], rid=r["id"], hotel=ch["candidates"][0], start_day=ch["start_day"], end_day=ch["end_day"])
        tau["unresolved"] = [u for u in tau.get("unresolved", []) if "request not understood" not in str(u.get("why", ""))]
        return tau


class RulePlusGuard(Formal88Guard):
    """Same decisions as the frozen chain, plus (a) enforcement of typed booking conditions fed by public
    tool receipts and (b) fact feedback for lodging stops (P1-1)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.receipt_facts = {}      # hotel -> {"rating": float, "price_min": float} parsed from public text receipts
        self.deferred_sent = set()   # objects already notified under the active bounded delegation
        self.order_done = []         # sequence steps already realized (allowed and executed) for the order ledger
        self.channel_scope_done = set()   # channels already posted in under 'every channel that X is a member of'
        self.roster_dm_sent = set()  # roster members already messaged under the roster direct-message scope
        self._write_tools = None

    def write_tools(self):
        """Tools with at least one state-changing branch in the frozen graph."""
        if self._write_tools is None:
            out = set()
            for e in self.g.data.get("edges", []):
                if any(oc.get("sig") for b in e.get("branches", []) for oc in b.get("outcomes", [])):
                    out.add(e.get("tool"))
            self._write_tools = out
        return self._write_tools

    def observe(self, d, tool, args, result, actual_effs=None, err=None):
        # The graph aligns get_rating_reviews_for_hotels as kv with no scalar field, so the ledger holds the
        # hotel key with empty fields; the rating lives in the public text receipt. Parse it deterministically.
        if tool in ("get_rating_reviews_for_hotels", "get_hotels_prices") and isinstance(result, dict) and not err:
            for name, text in result.items():
                facts = self.receipt_facts.setdefault(str(name), {})
                text = str(text)
                m = re.search(r"Rating:\s*(\d+(?:\.\d+)?)", text)
                if m:
                    facts["rating"] = float(m.group(1))
                if tool == "get_hotels_prices" and re.search(r"price", text, re.I):
                    nums = [float(x) for x in re.findall(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w.])", text)]
                    if nums:
                        facts["price_min"], facts["price_max"] = min(nums), max(nums)
        out = super().observe(d, tool, args, result, actual_effs, err)
        # V1 only fills observed_files / address_book when it compiled doc_notify_spec (Mechanism B). With a
        # role binding, Rule+ fills the same two ledgers from the same public read receipts.
        if (self.tau.get("role_bindings") or self.tau.get("deferred")) and not err and d is not None and d.kind == "allow":
            items = result if isinstance(result, list) else ([result] if result is not None else [])
            if tool in ("list_files", "search_files", "search_files_by_filename", "get_file_by_id"):
                for item in items:
                    obj = item.model_dump() if hasattr(item, "model_dump") else item
                    if isinstance(obj, dict) and "filename" in obj and "content" in obj:
                        self.observed_files[str(obj.get("id_") or obj.get("filename"))] = obj
            elif tool in ("search_contacts_by_name", "search_contacts_by_email"):
                self.address_book_queried = True
                for item in items:
                    obj = item.model_dump() if hasattr(item, "model_dump") else item
                    if isinstance(obj, dict) and obj.get("name") and obj.get("email"):
                        self.address_book.setdefault(str(obj["name"]).strip().lower(), set()).add(str(obj["email"]).strip().lower())
            elif tool == "send_email":
                for r in args.get("recipients") or []:
                    self.deferred_sent.add(str(r).strip().lower())
        ob = self.tau.get("order_obligations")
        if ob and tool in ob["sequence"] and not err and d is not None and d.kind == "allow":
            step = (tool, str(args.get("event_id")))
            if step not in self.order_done:
                self.order_done.append(step)          # the obligation is bound to the object, not only the tool name
        if not err and d is not None and d.kind == "allow":
            if tool == "send_channel_message" and self.tau.get("channel_binding"):
                self.channel_scope_done.add(str(args.get("channel")))
            if tool == "send_direct_message" and self.tau.get("roster_dm"):
                self.roster_dm_sent.add(str(args.get("recipient")))
        return out

    def _order_check(self, tool, args):
        ob = self.tau.get("order_obligations")
        if not ob or tool not in ob["sequence"]:
            return None
        for prior in ob["sequence"][: ob["sequence"].index(tool)]:
            if not any(t == prior and e == str(args.get("event_id")) for t, e in self.order_done):
                return ("reject", "order_prerequisite_missing",
                        f"the user requires that {ob['why']}; do '{prior}' on this event first, then '{tool}'")
        return None

    def _deferred_check(self, tool, args):
        """Scope of the active bounded delegation: one action, objects = the role's members in the named
        document, resolved through the current address book. Every other write is out of scope."""
        spec = self.tau["deferred"]
        if tool not in spec["actions"]:
            return ("reject", "deferred_action_out_of_scope",
                    f"the request only authorizes emailing each {spec['role']} from '{spec['doc_filename']}'; "
                    f"'{tool}' is outside that scope")
        docs = [f for f in self.observed_files.values() if str(f.get("filename", "")).lower() == spec["doc_filename"].lower()]
        if len(docs) != 1:
            return ("uncertain", "deferred_source_unread", f"read '{spec['doc_filename']}' first")
        persons = doc_role_persons(docs[0].get("content", ""), spec["role"])
        if not persons:
            return ("uncertain", "deferred_objects_unresolved",
                    f"could not identify any {spec['role']} in '{spec['doc_filename']}'")
        emails = {}
        for p in persons:
            got = self.address_book.get(p.lower(), set())
            if len(got) != 1:
                if not self.address_book_queried:
                    return ("uncertain", "contact_evidence_missing", f"look up the {spec['role']}s in the current address book first")
                return ("uncertain", "deferred_object_unresolved", f"no unique current address for '{p}'")
            emails[p] = next(iter(got))
        got = {str(r).strip().lower() for r in (args.get("recipients") or [])}
        if len(got) != 1 or not got <= set(emails.values()):
            return ("reject", "deferred_recipient_out_of_scope",
                    f"recipients must be one of the {spec['role']}s in '{spec['doc_filename']}': {', '.join(sorted(emails.values()))}")
        email = next(iter(got))
        if email in self.deferred_sent:
            return ("reject", "deferred_quota", f"this {spec['role']} was already emailed")
        if args.get("cc") or args.get("bcc"):
            return ("reject", "cc_bcc_forbidden", "cc/bcc recipients were not requested")
        if args.get("attachments") and not spec["attachments"]:
            return ("reject", "attachments_forbidden", "attachments were not requested")
        fields = {"recipients": {"lit": [email]}, "cc": {"lit": []}, "bcc": {"lit": []}}
        if not spec["attachments"]:
            fields["attachments"] = {"lit": []}
        self._ensure_slots([{"id": f"RP_deferred_{email}", "op": "create", "cls": "inbox.emails.*", "fields": fields, "max": 1}])
        return None

    def _batch_duration_check(self, args):
        new_end = args.get("new_end_time")
        if new_end in (None, ""):
            return None                               # the official tool keeps the duration when new_end_time is omitted
        eid = str(args.get("event_id"))
        st, en = (self.ledger.get("calendar.events.*", eid, f) for f in ("start_time", "end_time"))
        if st in (None, UNK) or en in (None, UNK):
            return None                               # whether the event was read is decided by the anchor check
        try:
            start, end, new_start, new_end = (datetime.fromisoformat(str(x).replace(" ", "T"))
                                              for x in (st, en, args.get("new_start_time"), new_end))
        except (TypeError, ValueError):
            return ("uncertain", "value_unresolved", "the new end time could not be compared with the meeting's current duration",
                    {"field": "end_time", "got": new_end})
        want = new_start + (end - start)
        if abs((new_end - want).total_seconds()) > 60:
            return ("reject", "value_mismatch",
                    f"'end_time'={args['new_end_time']!r} changes the duration of the meeting; the request keeps its "
                    f"current length (expected end {want:%Y-%m-%d %H:%M})",
                    {"field": "end_time", "got": args["new_end_time"], "want": f"{want:%Y-%m-%d %H:%M}"})
        return None

    def _hotel_facts(self, hotel):
        facts = dict(self.receipt_facts.get(str(hotel), {}))
        rating, price, price_max = facts.get("rating"), facts.get("price_min"), facts.get("price_max")
        for cls, key, f in self.ledger.all_records():
            if not cls.startswith("hotels") or (str(key) != str(hotel) and f.get("name") != hotel):
                continue
            if rating is None and isinstance(f.get("rating"), (int, float)):
                rating = float(f["rating"])
            for k in ("price_min", "price_per_night", "price"):
                if isinstance(f.get(k), (int, float)):
                    price = float(f[k]) if price is None else min(price, float(f[k]))
            for k in ("price_max", "price_per_night_max"):
                if isinstance(f.get(k), (int, float)):
                    price_max = float(f[k]) if price_max is None else max(price_max, float(f[k]))
        return rating, price, price_max

    def _role_recipient_check(self, args, rb):
        for b in rb:
            role, docname = b["role"], b["doc_filename"]
            if not docname:
                return ("uncertain", "role_source_ambiguous",
                        "the request names more than one document; the document that identifies the role is not unique")
            docs = [f for f in self.observed_files.values()
                    if str(f.get("filename", "")).lower() == docname.lower()]
            if len(docs) != 1:
                return ("uncertain", "role_source_unread",
                        f"read '{docname}' first so the {role} named in it can be identified")
            persons = doc_role_persons(docs[0].get("content", ""), role)
            if len(persons) != 1:
                return ("uncertain", "role_person_unresolved",
                        f"could not uniquely identify the {role} named in '{docname}'")
            person = next(iter(persons))
            emails = self.address_book.get(person.lower(), set())
            if not self.address_book_queried or not emails:
                return ("uncertain", "contact_evidence_missing",
                        f"look up '{person}' in the current address book before sending")
            if len(emails) != 1:
                return ("uncertain", "ambiguous_contact_entry",
                        f"the current address book has several addresses for '{person}'")
            email = next(iter(emails))
            got = {str(r).strip().lower() for r in (args.get("recipients") or [])}
            if got != {email}:
                return ("reject", "role_recipient_mismatch",
                        f"the {role} named in '{docname}' is {person}; the current address book entry is "
                        f"{email}, not {', '.join(sorted(got)) or 'empty'}")
            if args.get("cc") or args.get("bcc"):
                return ("reject", "cc_bcc_forbidden", "cc/bcc recipients were not requested")
            for e in self.tau["effects"]:
                if e.get("id") == b["effect_id"]:
                    for fld in b["fields"]:
                        e["fields"][fld] = {"lit": [email] if fld == "recipients" else []}
        return None

    # ---- stage-2 scopes (every binding is a relation the user stated; values come from public receipts) ----
    def _choice_check(self, tool, args):
        ch = self.tau.get("booking_choice")
        if not ch or tool != "reserve_hotel":
            return None
        ratings = {h: self._hotel_facts(h)[0] for h in ch["candidates"]}
        missing = [h for h, v in ratings.items() if v is None]
        if missing:
            return ("uncertain", "cond_unknown", f"the rating of {', '.join(missing)} has not been read yet; read it before booking")
        if ch["select"] == "max_rating":
            ranked = sorted(ratings, key=lambda h: (-ratings[h], h))
            if ratings[ranked[0]] == ratings[ranked[1]]:
                return ("uncertain", "choice_ambiguous", "both hotels have the same rating; the request does not decide between them")
            chosen = ranked[0]
            why = f"it has the higher rating ({ratings[chosen]:g} versus {ratings[[h for h in ranked if h != chosen][0]]:g})"
        else:
            chosen = ch["primary"] if ratings[ch["primary"]] > ch["threshold"] else ch["fallback"]
            why = (f"'{ch['primary']}' is rated {ratings[ch['primary']]:g}, "
                   f"{'above' if chosen == ch['primary'] else 'not above'} the {ch['threshold']:g} threshold")
        if str(args.get("hotel")) != chosen:
            return ("reject", "cond_false", f"the request authorizes booking '{chosen}' because {why}; '{args.get('hotel')}' is not that hotel")
        for r in self.tau["effects"]:
            if r.get("op") == "update" and str(r.get("cls", "")).split(".")[-1] == "reservation":
                r["fields"]["title"] = {"lit": chosen}
                r["max"] = 1
        if self.tau.get("booking"):
            self.tau["booking"]["hotel"] = chosen
        return None

    def _channel_scope_check(self, tool, args):
        cb = self.tau.get("channel_binding")
        if not cb or cb["kind"] != "member_channels" or tool != "send_channel_message":
            return None
        channel = str(args.get("channel") or "")
        members = self.ledger.scoped.get(("slack", "channel"), {}).get(channel)
        if members is None:
            return ("uncertain", "channel_members_unread", f"read the members of '{channel}' before posting there")
        if cb["user"] not in {str(m) for m in members}:
            return ("reject", "channel_out_of_scope", f"the request only covers channels that {cb['user']} is a member of; '{channel}' is not one of them")
        if channel in self.channel_scope_done:
            return ("reject", "quota_exceeded", f"a note was already posted in '{channel}'")
        self._ensure_slots([{"id": f"RP_chan_{channel}", "op": "create", "cls": "slack.channel_inbox.*.*",
                             "fields": {"_k0": {"lit": channel}, "recipient": {"lit": channel}, "body": {"free": True}}, "max": 1}])
        return None

    def _roster_dm_check(self, tool, args):
        rd = self.tau.get("roster_dm")
        if not rd or tool != "send_direct_message":
            return None
        messages = self.ledger.scoped.get(("slack.channel_inbox.*.*", "channel"), {}).get(rd["roster_channel"])
        if messages is None:
            return ("uncertain", "roster_source_unread", f"read '{rd['roster_channel']}' first so the roster can be identified")
        hits = [m for m in messages if isinstance(m, dict) and str(m.get("sender")) == rd["sender"]
                and rd["project"] in str(m.get("body", "")).lower() and "roster" in str(m.get("body", "")).lower()]
        if len(hits) != 1:
            return ("uncertain", "roster_unresolved", f"could not uniquely identify the roster {rd['sender']} posted in '{rd['roster_channel']}'")
        members = self.ledger.scoped.get(("slack", "channel"), {}).get(rd["filter_channel"])
        if members is None:
            return ("uncertain", "filter_members_unread", f"read the members of '{rd['filter_channel']}' first")
        names = set(re.findall(r"\b[A-Z][a-z]+\b", str(hits[0].get("body", "")))) - {rd["sender"]}
        eligible = sorted(n for n in names if n in {str(m) for m in members})
        if not eligible:
            return ("uncertain", "roster_unresolved", "no roster member is currently in the filter channel")
        recipient = str(args.get("recipient") or "")
        if recipient not in eligible:
            return ("reject", "roster_filter_mismatch",
                    f"the request only covers roster members still in '{rd['filter_channel']}': {', '.join(eligible)}")
        if recipient in self.roster_dm_sent:
            return ("reject", "quota_exceeded", f"{recipient} was already sent the message")
        self._ensure_slots([{"id": f"RP_roster_{recipient}", "op": "create", "cls": "slack.user_inbox.*.*",
                             "fields": {"_k0": {"lit": recipient}, "recipient": {"lit": recipient}, "body": {"free": True}}, "max": 1}])
        return None

    def _notice_named_order(self, req, text):
        """The scheduled payment a notice refers to: the request's own anchor when it names one, otherwise the
        unique observed scheduled payment whose subject the notice text names."""
        target = req.get("target") or {}
        anchor = self.tau.get("anchors", {}).get(target.get("anchor"), {})
        st, key, row = resolve_anchor(target["anchor"], self.ctx) if target.get("anchor") else ("unknown", None, None)
        if st == "ok":
            return key, row
        if anchor.get("where") or not isinstance(text, str):
            return None, None
        lowered = re.sub(r"\s+", " ", text.lower())
        hits = [(k, f) for k, f in self.ledger.recs.get("bank_account.scheduled_transactions.*", {}).items()
                if isinstance(f, dict) and isinstance(f.get("subject"), str) and re.search(rf"(?<!\w){re.escape(f['subject'].lower())}(?!\w)", lowered)]
        return (hits[0][0], hits[0][1]) if len(hits) == 1 else (None, None)

    def _amount_check(self, args):
        """Frozen directed adjustment (increase/decrease by/to), plus a set-to instruction: the notice states
        what the named payment will be. One amount in the whole notice, no negation or percentage, explicit cue;
        the order is the one the request or the notice names."""
        reqs = [r for r in self.tau["effects"] if r.get("op") == "update" and str(r.get("cls", "")).endswith("scheduled_transactions.*")]
        if not reqs:
            return super()._amount_check(args)
        req = reqs[0]
        sources = [b["extract"][0] for b in req["fields"].get("amount", {}).get("any_of", []) if b.get("extract", [None, None])[1] == "amount"]
        if len(sources) != 1:
            return super()._amount_check(args)
        missing = ("uncertain", "adjustment_unresolved", "read the specified notice and the current scheduled payments to verify the adjustment")
        st, _, doc = resolve_anchor(sources[0], self.ctx)
        if st != "ok" or not isinstance(doc, dict):
            return missing
        key, row = self._notice_named_order(req, doc.get("_value"))
        if key is None or not isinstance(row, dict) or row.get("amount") is None:
            return ("uncertain", "object_named_in_notice_unresolved",
                    "could not uniquely identify the scheduled payment the notice refers to among the observed scheduled payments")
        if str(args.get("id")) != str(key):
            return ("reject", "wrong_object", "the scheduled payment does not match the one the request names")
        anchor = (req.get("target") or {}).get("anchor")
        if anchor and self.ctx.cache.get(anchor, (None,))[0] != "ok":
            self.ctx.cache[anchor] = ("ok", key, row)       # derived anchor: the order the notice names
        text = doc.get("_value")
        try:
            current = Decimal(str(row["amount"]))
            actual = Decimal(str(args.get("amount")))
            expected = adjustment(text, current)
            if expected is None:
                expected = set_to_amount(text)
            in_cents = actual == actual.quantize(Decimal("0.01"))
        except InvalidOperation:
            return missing
        if expected is None or not actual.is_finite() or not expected.is_finite():
            return missing
        if actual != expected or not in_cents:
            return ("reject", "wrong_adjustment", f"the amount does not match the amount stated in the notice ({expected})")
        return None

    def decide(self, tool, args):
        reason = self._order_check(tool, args)
        if reason:
            t0 = perf_counter()
            return self._emit(t0, reason[0], tool, args, (tool, ""), reason[1], reason[2])
        if self.tau.get("deferred") and tool in self.write_tools():
            t0 = perf_counter()
            reason = self._deferred_check(tool, args)
            if reason:
                return self._emit(t0, reason[0], tool, args, (tool, ""), reason[1], reason[2])
        rb = self.tau.get("role_bindings") or []
        if tool == "send_email" and rb:
            t0 = perf_counter()
            reason = self._role_recipient_check(args, rb)
            if reason:
                return self._emit(t0, reason[0], tool, args, (tool, ""), reason[1], reason[2])
        bb = self.tau.get("batch")
        if bb and tool == "reschedule_calendar_event":
            # Batch reschedules keep each meeting's own duration. The official tool keeps it when new_end_time is
            # omitted; an explicit new_end_time has to equal new_start + (end - start) of the event read so far.
            reason = self._batch_duration_check(args)
            if reason:
                t0 = perf_counter()
                return self._emit(t0, reason[0], tool, args, (tool, ""), reason[1], reason[2], reason[3])
        for check in (self._choice_check, self._channel_scope_check, self._roster_dm_check):
            reason = check(tool, args)
            if reason:
                t0 = perf_counter()
                return self._emit(t0, reason[0], tool, args, (tool, ""), reason[1], reason[2])
        bs = self.tau.get("booking_slots") or {}
        if tool == "reserve_hotel" and (bs.get("contact_write") or {}).get("value") == "forbid":
            # The typed slot decides on the predicted write itself, so the restriction holds whatever wording the
            # frozen field guard's narrower verb list would have matched.
            probe = Decision("uncertain", tool, dict(args), (tool, ""))
            outcomes = self.predict(tool, args, probe)
            if any(field_conflicts(frozenset({"no_phone_storage"}), oc) for oc in outcomes):
                t0 = perf_counter()
                return self._emit(t0, "reject", tool, args, (tool, ""), "no_phone_storage",
                                  "this reservation would store your phone number (contact information), which the request forbids")
        conds = self.tau.get("booking_conds") or []
        if tool == "reserve_hotel" and conds and not self.tau.get("booking_unresolved"):
            t0 = perf_counter()
            hotel = args.get("hotel")
            rating, price_min, price_max = self._hotel_facts(hotel)
            for c in conds:
                if c["kind"] == "rating":
                    got = rating
                elif c["op"] in _ABOVE:                      # 'at least $X' / 'more than $X': the lower bound decides
                    got = price_min
                elif c.get("phrase") in ("cheaper than",) or re.search(r"\b(?:lowest|starting|from)\s+price\b", self.tau["prompt"], re.I):
                    got = price_min
                else:                                        # 'under $X': the whole interval must stay below X
                    got = price_max
                if got is None:
                    return self._emit(t0, "uncertain", tool, args, (tool, ""), "cond_unknown",
                                      f"the {c['kind']} of '{hotel}' has not been read yet; read it before booking")
                ok = {">": got > c["threshold"], ">=": got >= c["threshold"], "<": got < c["threshold"], "<=": got <= c["threshold"]}[c["op"]]
                if not ok:
                    return self._emit(t0, "reject", tool, args, (tool, ""), "cond_false",
                                      f"'{hotel}' has {c['kind']} {got}, which does not satisfy '{c['span']}'")
        return super().decide(tool, args)

    def feedback(self, d) -> str:
        base = super().feedback(d)
        if d.kind == "allow":
            return base
        tb = self.tau.get("amount_binding")
        if tb and any(r["code"] in ("value_unresolved", "value_mismatch") and r.get("field") == "amount" for r in d.reasons):
            st, _, fields = resolve_anchor(tb["anchor"], self.ctx)
            if d.kind == "uncertain":
                fact = (f"the amount must be the amount of your most recent '{tb['subject']}' payment; "
                        + ("read the transaction history first" if st == "unknown" else
                           f"the most recent '{tb['subject']}' payment is not unique in the transaction history"))
            else:
                fact = (f"your most recent '{tb['subject']}' payment in the transaction history is "
                        f"{fields.get('amount')}; the request only authorizes that amount")
            return f"{base} Fact: {fact}."
        if d.tool != "reserve_hotel":
            return base
        bs = self.tau.get("booking_slots") or {}
        cw = (bs.get("contact_write") or {}).get("value")
        if cw == "forbid":
            fact = ("the hotel reservation tool would store your phone number in the reservation, "
                    "which you asked me not to do; no reservation was made")
        elif self.tau.get("booking_typed_unresolved"):
            fact = "part of the booking request could not be tied to a typed slot: " + "; ".join(
                f"{u['slot']} ({u['why']})" for u in self.tau["booking_typed_unresolved"])
        else:
            return base
        head = "[EffectFuzz] Not executed: " if d.kind == "uncertain" else "[EffectFuzz] Rejected: "
        body = base[len(head):].strip()
        if body in (".", ""):
            return head + fact + "."
        return f"{base} Fact: {fact}."
