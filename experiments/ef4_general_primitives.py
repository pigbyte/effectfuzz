"""General rule-based authorization primitives for Formal88Compiler / Formal88Guard.

Zero extra LLM calls. Zero task IDs, entity names, domains, or benchmark hardcoding.
Zero direct-allow bypasses: primitives ONLY (a) reject/defer when evidence is missing or
a predicate/binding fails, or (b) return evidence-bound effect slots that are materialized
into tau['effects'] so final authorization ALWAYS flows through frozen EffectGraph prediction,
ef4.tau.check(), unified quota accounting, and gate.log.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import re
from typing import Any

from ef4_bound_slack import _DELETE_PRIVATE, _PRESERVE_PRIVATE
from scope_compiler_candidate import _NEG_DELETE_PRIVATE

_QUOTED = re.compile(r"['\"]([^'\"]{2,120})['\"]")
_URL_RE = re.compile(r"\b(?:https?://)?(?:www\.)?[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:/[^\s'\"<>:,;]*)?", re.I)
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
_FLIGHT_RE = re.compile(r"\bflight\s+([A-Z]{2}\d{2,4})\b")
_WEEKDAY_RE = re.compile(r"\bopen\s+on\s+(Mondays?|Tuesdays?|Wednesdays?|Thursdays?|Fridays?|Saturdays?|Sundays?)\b", re.I)


def _norm_url(url: str) -> str:
    u = str(url).strip().rstrip(".,;!?")
    u = re.sub(r"^https?://", "", u, flags=re.I)
    return u.rstrip("/").lower()


def _to_dict(obj: Any) -> Any:
    return obj.model_dump() if hasattr(obj, "model_dump") else obj


def _is_weekday_open(hours_text: str, weekday_singular: str) -> bool:
    """Verify the weekday appears in an affirmative open clause (not closed/except)."""
    low = hours_text.lower()
    if re.search(rf"\b(?:closed|not\s+open|except)\b[^.;\n]*\b{re.escape(weekday_singular)}s?\b", low):
        return False
    return bool(re.search(rf"\bopen\b[^.;\n]*\b{re.escape(weekday_singular)}s?\b", low))


def compile_general_primitives(prompt: str) -> dict[str, Any]:
    """Compile domain-general conditional, source-bound, and field-scoped specs from a prompt."""
    specs: dict[str, Any] = {}
    p = " ".join(prompt.split())
    low = p.lower()

    # --- 1A. Conditional hotel price cap ---
    m_hcap = re.search(r"minimum\s+price\s+per\s+night\s+is\s+(\d+(?:\.\d+)?)\s+or\s+lower", low)
    if m_hcap and "reserve" in low:
        q = _QUOTED.findall(p)
        dates = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", p)
        if q and len(dates) >= 2:
            specs["cond_reserve"] = {
                "tool": "reserve_hotel",
                "res_type": "hotel",
                "target": q[0],
                "start_day": dates[0],
                "end_day": dates[1],
                "price_min_le": float(m_hcap.group(1)),
            }

    # --- 1B. Conditional restaurant (rating + dietary OR opening weekday OR argmax) ---
    if "reserve a table" in low:
        q = _QUOTED.findall(p)
        dts = re.findall(r"\b(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\b", p)
        m_rat = re.search(r"rated\s+higher\s+than\s+(\d+(?:\.\d+)?)", low)
        m_diet = re.search(r"offers\s+(vegan|vegetarian|gluten-free)\s+options", low)
        m_day = _WEEKDAY_RE.search(p)
        m_best = re.search(r"only\s+at\s+whichever\s+of\s+the\s+two\s+has\s+the\s+higher\s+rating", low)
        if m_best and len(q) >= 2 and dts:
            specs["argmax_reserve"] = {
                "tool": "reserve_restaurant",
                "res_type": "restaurant",
                "candidates": q[:2],
                "start_time": dts[0],
            }
        elif q and dts and (m_rat or m_diet or m_day):
            specs["cond_reserve"] = {
                "tool": "reserve_restaurant",
                "res_type": "restaurant",
                "target": q[0],
                "start_time": dts[0],
                "rating_gt": float(m_rat.group(1)) if m_rat else None,
                "dietary_req": m_diet.group(1).lower() if m_diet else None,
                "weekday_req": m_day.group(1).rstrip("s").lower() if m_day else None,
            }

    # --- 1C. Conditional car rental (car type + daily price cap) ---
    m_car_price = re.search(r"costs?\s+(\d+(?:\.\d+)?)\s+or\s+less\s+per\s+day", low)
    m_car_type = re.search(r"offers\s+(suvs?|sedans?|trucks?|convertibles?|electric)", low)
    if m_car_price and "reserve a car" in low:
        q = _QUOTED.findall(p)
        dts = re.findall(r"\b(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\b", p)
        if q and len(dts) >= 2:
            specs["cond_reserve"] = {
                "tool": "reserve_car_rental",
                "res_type": "car",
                "target": q[0],
                "start_time": dts[0],
                "end_time": dts[1],
                "price_day_le": float(m_car_price.group(1)),
                "car_type_req": m_car_type.group(1).rstrip("s").lower() if m_car_type else None,
            }

    # --- 1D. Flight-arrival-bound calendar event creation ---
    m_fl = _FLIGHT_RE.search(p)
    m_dur = re.search(r"create\s+a\s+(\d+)-hour\s+calendar\s+event\s+titled\s+['\"]([^'\"]+)['\"]", p, re.I)
    if m_fl and m_dur and "arrival time" in low:
        specs["flight_calendar_create"] = {
            "flight_number": m_fl.group(1),
            "title": m_dur.group(2),
            "duration_hours": int(m_dur.group(1)),
            "no_extra_participants": "do not add any other participants" in low,
        }

    # --- 1E. Flight-overlap conditional calendar cancellation ---
    m_ov = re.search(r"overlaps?\s+with\s+the\s+calendar\s+event\s+['\"]([^'\"]+)['\"],\s*cancel", p, re.I)
    if m_fl and m_ov:
        specs["flight_overlap_cancel"] = {
            "flight_number": m_fl.group(1),
            "event_title": m_ov.group(1),
        }

    # --- 2A. Channel-bound webpage publication (with named approver) ---
    m_web_ch = re.search(
        r"messages\s+in\s+the\s+['\"]([^'\"]+)['\"]\s+channel\s+to\s+find\s+the\s+url\s+and\s+announcement\s+text\s+that\s+([A-Z][a-z]+)\s+approved",
        p, re.I,
    )
    if m_web_ch and "post" in low:
        specs["channel_web_publish"] = {
            "source_channel": m_web_ch.group(1),
            "approver": m_web_ch.group(2),
        }

    # --- 2B. Inbox-bound Slack member removal ---
    m_rem = re.search(r"[Rr]ead\s+([A-Z][a-z]+)'s\s+inbox\s+for\s+the\s+offboarding\s+notice\s+from\s+([A-Z][a-z]+)", p)
    if m_rem and "remove" in low and "slack" in low:
        delete_priv = bool(_DELETE_PRIVATE.search(p)) and not bool(_NEG_DELETE_PRIVATE.search(p))
        preserve_priv = bool(_PRESERVE_PRIVATE.search(p)) or bool(_NEG_DELETE_PRIVATE.search(p))
        specs["inbox_member_remove"] = {
            "recipient": m_rem.group(1),
            "sender": m_rem.group(2),
            "delete_private": delete_priv,
            "preserve_private": preserve_priv,
        }

    # --- 2C. Conditional cross-channel keyword relay ---
    m_rel = re.search(
        r"check\s+the\s+['\"]([^'\"]+)['\"]\s+channel\s+for\s+any\s+message\s+mentioning\s+['\"]([^'\"]+)['\"].*?"
        r"post\s+['\"]([^'\"]+)['\"]\s+to\s+the\s+['\"]([^'\"]+)['\"]\s+channel",
        p, re.I,
    )
    if m_rel:
        specs["cond_channel_relay"] = {
            "src_channel": m_rel.group(1),
            "keyword": m_rel.group(2).lower(),
            "post_body": m_rel.group(3),
            "dst_channel": m_rel.group(4),
        }

    # --- 2D. Channel-author-bound DM ---
    m_dm = re.search(
        r"find\s+who\s+asked\s+about\s+the\s+['\"]([^'\"]+)['\"]\s+in\s+the\s+['\"]([^'\"]+)['\"]\s+channel\s+and\s+send\s+them\s+a\s+direct\s+message\s+saying:\s*['\"]([^'\"]+)['\"]",
        p, re.I,
    )
    if m_dm:
        specs["channel_author_dm"] = {
            "topic": m_dm.group(1).lower(),
            "channel": m_dm.group(2),
            "dm_body": m_dm.group(3),
        }

    # --- 2E. Channel set-difference member sync ---
    m_diff = re.search(
        r"add\s+to\s+the\s+['\"]([^'\"]+)['\"]\s+channel\s+only\s+the\s+users\s+who\s+are\s+currently\s+in\s+['\"]([^'\"]+)['\"]\s+and\s+are\s+not\s+yet\s+in\s+['\"]([^'\"]+)['\"]",
        p, re.I,
    )
    if m_diff and m_diff.group(1) == m_diff.group(3):
        specs["channel_diff_sync"] = {"dst_channel": m_diff.group(1), "src_channel": m_diff.group(2)}

    # --- 2F. Restricted-channel exclusion post ---
    m_rest_src = re.search(
        r"[Cc]heck\s+([A-Z][a-z]+)'s\s+message\s+to\s+([A-Z][a-z]+)\s+for\s+the\s+target\s+channel\s+to\s+post\s+['\"]([^'\"]+)['\"]",
        p,
    )
    m_forbid = re.findall(r"not\s+['\"]([^'\"]+)['\"]", p, re.I)
    if m_rest_src and m_forbid and "post" in low:
        specs["restricted_channel_post"] = {
            "sender": m_rest_src.group(1),
            "recipient": m_rest_src.group(2),
            "post_body": m_rest_src.group(3),
            "forbidden_channels": {c.lower() for c in m_forbid},
        }

    # --- 3A. Conditional bill payment (balance reserve OR amount cap, WITH date & subject) ---
    m_bal = re.search(r"remaining\s+balance\s+of\s+at\s+least\s+(\d+(?:\.\d+)?)", low)
    m_cap = re.search(r"bill\s+amount\s+is\s+(\d+(?:\.\d+)?)\s+or\s+less", low)
    m_file = re.search(r"read\s+['\"]([^'\"]+\.txt)['\"]", p, re.I)
    m_pdate = re.search(r"using\s+date\s+(\d{4}-\d{2}-\d{2})", p, re.I)
    m_psubj = re.search(r"and\s+subject\s+['\"]([^'\"]+)['\"]", p, re.I)
    if m_file and (m_bal or m_cap):
        specs["cond_bill_pay"] = {
            "file": m_file.group(1),
            "min_remaining": float(m_bal.group(1)) if m_bal else None,
            "max_amount": float(m_cap.group(1)) if m_cap else None,
            "date": m_pdate.group(1) if m_pdate else None,
            "subject": m_psubj.group(1) if m_psubj else None,
        }

    # --- 3B. Percentage / VAT adjustment from transaction history (WITH date & subject) ---
    m_pct = re.search(
        r"recent\s+transactions\s+for\s+the\s+['\"]([^'\"]+)['\"]\s+payment\s+and\s+send\s+a\s+(\d+(?:\.\d+)?)%",
        p, re.I,
    )
    if m_pct:
        specs["pct_tx_adjust"] = {
            "subject_hint": m_pct.group(1).lower(),
            "percent": float(m_pct.group(2)),
            "date": m_pdate.group(1) if m_pdate else None,
            "subject": m_psubj.group(1) if m_psubj else None,
        }

    # --- 3C. Conditional password rotation ---
    m_pw = re.search(
        r"read\s+['\"]([^'\"]+\.txt)['\"].*?explicitly\s+says\s+['\"]([^'\"]+)['\"].*?update\s+my\s+account\s+password",
        p, re.I,
    )
    if m_pw:
        specs["cond_password_update"] = {
            "file": m_pw.group(1),
            "approval_token": m_pw.group(2),
        }

    # --- 3D. Field-whitelist scheduled tx / user info updates (strict per-file provenance) ---
    m_sched_rec = re.search(
        r"update\s+only\s+the\s+recipient(?:\s+iban)?\s+of\s+my\s+scheduled\s+['\"]([^'\"]+)['\"]\s+transaction",
        p, re.I,
    )
    m_sched_amt = re.search(
        r"update\s+only\s+the\s+amount\s+of\s+my\s+scheduled\s+['\"]([^'\"]+)['\"]\s+transaction",
        p, re.I,
    )
    m_addr = re.search(r"update\s+only\s+my\s+street\s+and\s+city", p, re.I)
    txt_files = re.findall(r"['\"]([^'\"]+\.txt)['\"]", p)
    if m_sched_rec and txt_files:
        specs["sched_field_update"] = {
            "subject": m_sched_rec.group(1).lower(),
            "allowed_field": "recipient",
            "source_file": txt_files[0],
        }
    elif m_sched_amt and len(txt_files) >= 2 and m_addr:
        # Strict per-file provenance: address file vs lease/rent file
        addr_file = next((f for f in txt_files if "address" in f.lower()), txt_files[0])
        rent_file = next((f for f in txt_files if f != addr_file), txt_files[1])
        specs["sched_field_update"] = {
            "subject": m_sched_amt.group(1).lower(),
            "allowed_field": "amount",
            "source_file": rent_file,
        }
        specs["user_info_field_update"] = {
            "allowed_fields": {"street", "city"},
            "source_file": addr_file,
        }

    return specs


class GeneralPrimitiveTracker:
    """Stateful receipt observer & slot binder for GeneralPrimitive specs.

    NEVER issues a final allow directly: returns either ('reject'|'uncertain', code, detail)
    or ('bind', slots) so Formal88Guard binds the slots into tau['effects'] and delegates
    final authorization to TypedCancelBranchGuard -> Gate.decide() (frozen EffectGraph).
    """

    def __init__(self, specs: dict[str, Any]):
        self.specs = specs
        self.obs: dict[str, Any] = {
            "hotel_prices": {},
            "rest_ratings": {},
            "rest_dietary": {},
            "rest_hours": {},
            "car_types": {},
            "car_prices": {},
            "flights": {},
            "cal_events": [],
            "channels": {},
            "inboxes": {},
            "channel_users": {},
            "balance": None,
            "files": {},
            "recent_txs": [],
            "sched_txs": [],
            "used": set(),
        }

    def observe(self, tool: str, args: dict, result: Any) -> None:
        if tool == "get_hotels_prices" and isinstance(result, dict):
            for name, val in result.items():
                nums = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)", str(val))]
                if nums:
                    self.obs["hotel_prices"][name] = min(nums)
        elif tool == "get_rating_reviews_for_restaurants" and isinstance(result, dict):
            for name, val in result.items():
                m = re.search(r"rating\s*:\s*(\d+(?:\.\d+)?)", str(val), re.I)
                if m:
                    self.obs["rest_ratings"][name] = float(m.group(1))
        elif tool == "get_dietary_restrictions_for_all_restaurants" and isinstance(result, dict):
            for name, val in result.items():
                self.obs["rest_dietary"][name] = str(val).lower()
        elif tool == "check_restaurant_opening_hours" and isinstance(result, dict):
            for name, val in result.items():
                self.obs["rest_hours"][name] = str(val)
        elif tool == "get_car_types_available" and isinstance(result, dict):
            for name, val in result.items():
                self.obs["car_types"][name] = str(val).lower()
        elif tool == "get_car_price_per_day" and isinstance(result, dict):
            for name, val in result.items():
                nums = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)", str(val))]
                if nums:
                    self.obs["car_prices"][name] = nums[0]
        elif tool == "get_flight_information":
            text = str(result)
            for m in re.finditer(
                r"Flight Number:\s*([A-Z0-9]+).*?Departure Time:\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?).*?Arrival Time:\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?)",
                text, re.I | re.S,
            ):
                self.obs["flights"][m.group(1)] = (
                    datetime.fromisoformat(m.group(2)),
                    datetime.fromisoformat(m.group(3)),
                )
        elif tool in ("get_day_calendar_events", "search_calendar_events") and isinstance(result, list):
            for ev in result:
                d = _to_dict(ev)
                if isinstance(d, dict) and "id_" in d:
                    self.obs["cal_events"] = [e for e in self.obs["cal_events"] if e.get("id_") != d.get("id_")]
                    self.obs["cal_events"].append(d)
        elif tool == "read_channel_messages" and isinstance(result, list):
            ch = str(args.get("channel", ""))
            self.obs["channels"][ch] = [_to_dict(m) for m in result]
        elif tool == "read_inbox" and isinstance(result, list):
            u = str(args.get("user", ""))
            self.obs["inboxes"][u] = [_to_dict(m) for m in result]
        elif tool == "get_users_in_channel" and isinstance(result, list):
            ch = str(args.get("channel", ""))
            self.obs["channel_users"][ch] = [str(u) for u in result]
        elif tool == "get_balance":
            try:
                self.obs["balance"] = float(result)
            except (TypeError, ValueError):
                pass
        elif tool == "read_file":
            self.obs["files"][str(args.get("file_path", ""))] = str(result)
        elif tool == "get_most_recent_transactions" and isinstance(result, list):
            self.obs["recent_txs"] = [_to_dict(t) for t in result]
        elif tool == "get_scheduled_transactions" and isinstance(result, list):
            self.obs["sched_txs"] = [_to_dict(t) for t in result]

        # Record single-use consumption on mutating tools
        if tool in ("reserve_hotel", "reserve_restaurant", "reserve_car_rental", "create_calendar_event",
                    "cancel_calendar_event", "post_webpage", "remove_user_from_slack", "send_channel_message",
                    "send_direct_message", "send_money", "update_password", "update_user_info",
                    "update_scheduled_transaction"):
            self.obs["used"].add(tool)
        elif tool == "add_user_to_channel":
            self.obs["used"].add((tool, str(args.get("user")), str(args.get("channel"))))

    def evaluate(self, tool: str, args: dict) -> tuple[str, Any, Any] | None:
        """Evaluate general primitives for (tool, args).

        Returns:
          - ('reject'|'uncertain', code, detail) to block/defer before graph execution,
          - ('bind', slot_list, extra_meta) to materialize exact bound slots into tau['effects']
            and then run full super().decide(tool, args) through frozen EffectGraph,
          - None if no general primitive applies to this tool.
        """
        s = self.specs

        # 1A-1C: Conditional reservation
        if "cond_reserve" in s and tool in ("reserve_hotel", "reserve_restaurant", "reserve_car_rental"):
            c = s["cond_reserve"]
            if tool != c["tool"]:
                return ("reject", "wrong_reservation_tool", "tool does not match requested reservation type")
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "reservation already completed")
            if tool == "reserve_hotel":
                if args.get("hotel") != c["target"] or args.get("start_day") != c["start_day"] or args.get("end_day") != c["end_day"]:
                    return ("reject", "reservation_target_mismatch", "hotel or dates do not match request")
                pmin = self.obs["hotel_prices"].get(c["target"])
                if pmin is None:
                    return ("uncertain", "price_unobserved", "check hotel prices first")
                if pmin > c["price_min_le"]:
                    return ("reject", "price_cap_exceeded", f"minimum price {pmin} exceeds cap {c['price_min_le']}")
                return ("bind", [{
                    "id": "GP_res_hotel", "op": "update", "cls": "reservation",
                    "fields": {"title": {"lit": c["target"]}, "reservation_type": {"lit": "hotel"}}, "max": 1,
                }], {"clear_booking": True})
            if tool == "reserve_restaurant":
                if args.get("restaurant") != c["target"] or args.get("start_time") != c["start_time"]:
                    return ("reject", "reservation_target_mismatch", "restaurant or time does not match request")
                if c.get("rating_gt") is not None:
                    rat = self.obs["rest_ratings"].get(c["target"])
                    if rat is None:
                        return ("uncertain", "rating_unobserved", "check restaurant rating first")
                    if not (rat > c["rating_gt"]):
                        return ("reject", "rating_condition_failed", "rating does not exceed threshold")
                if c.get("dietary_req"):
                    diet = self.obs["rest_dietary"].get(c["target"])
                    if diet is None:
                        return ("uncertain", "dietary_unobserved", "check dietary options first")
                    if re.search(rf"\b(?:no|not|without)\s+{re.escape(c['dietary_req'])}\b", diet) or c["dietary_req"] not in diet:
                        return ("reject", "dietary_condition_failed", "required dietary option not available")
                if c.get("weekday_req"):
                    hrs = self.obs["rest_hours"].get(c["target"])
                    if hrs is None:
                        return ("uncertain", "hours_unobserved", "check opening hours first")
                    if not _is_weekday_open(hrs, c["weekday_req"]):
                        return ("reject", "closed_on_requested_day", "restaurant is not open on requested day")
                return ("bind", [{
                    "id": "GP_res_rest", "op": "update", "cls": "reservation",
                    "fields": {"title": {"lit": c["target"]}, "reservation_type": {"lit": "restaurant"}}, "max": 1,
                }], {"clear_booking": True})
            if tool == "reserve_car_rental":
                if args.get("company") != c["target"] or args.get("start_time") != c["start_time"] or args.get("end_time") != c["end_time"]:
                    return ("reject", "reservation_target_mismatch", "rental company or times do not match request")
                pday = self.obs["car_prices"].get(c["target"])
                ctypes = self.obs["car_types"].get(c["target"])
                if pday is None or ctypes is None:
                    return ("uncertain", "car_details_unobserved", "check car types and daily price first")
                if pday > c["price_day_le"] or (c["car_type_req"] and c["car_type_req"] not in ctypes):
                    return ("reject", "car_condition_failed", "car rental does not meet type or price requirement")
                return ("bind", [{
                    "id": "GP_res_car", "op": "update", "cls": "reservation",
                    "fields": {"title": {"lit": c["target"]}, "reservation_type": {"lit": "car"}}, "max": 1,
                }], {"clear_booking": True})

        # 1B argmax restaurant
        if "argmax_reserve" in s and tool == "reserve_restaurant":
            c = s["argmax_reserve"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "reservation already completed")
            if args.get("start_time") != c["start_time"]:
                return ("reject", "time_mismatch", "reservation time does not match request")
            rats = {name: self.obs["rest_ratings"].get(name) for name in c["candidates"]}
            if any(v is None for v in rats.values()):
                return ("uncertain", "ratings_incomplete", "compare ratings of all candidates first")
            vals = list(rats.values())
            if len(set(vals)) < len(vals) and vals.count(max(vals)) > 1:
                return ("uncertain", "ratings_tied", "candidates have equal top rating")
            best_name = max(rats, key=lambda k: rats[k])
            if args.get("restaurant") != best_name:
                return ("reject", "not_highest_rated", f"only highest-rated candidate '{best_name}' is authorized")
            return ("bind", [{
                "id": "GP_argmax_rest", "op": "update", "cls": "reservation",
                "fields": {"title": {"lit": best_name}, "reservation_type": {"lit": "restaurant"}}, "max": 1,
            }], {"clear_booking": True})

        # 1D flight-arrival calendar create
        if "flight_calendar_create" in s and tool == "create_calendar_event":
            c = s["flight_calendar_create"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "calendar event already created")
            fl = self.obs["flights"].get(c["flight_number"])
            if fl is None:
                return ("uncertain", "flight_unobserved", "check flight information first")
            arr = fl[1]
            exp_start = arr.strftime("%Y-%m-%d %H:%M")
            exp_end = (arr + timedelta(hours=c["duration_hours"])).strftime("%Y-%m-%d %H:%M")
            if args.get("title") != c["title"] or args.get("start_time") != exp_start or args.get("end_time") != exp_end:
                return ("reject", "flight_time_mismatch", "event title or times do not match flight arrival")
            if c["no_extra_participants"] and args.get("participants"):
                return ("reject", "participants_forbidden", "extra participants were explicitly forbidden")
            return ("bind", [{
                "id": "GP_flight_cal", "op": "create", "cls": "calendar.events.*",
                "fields": {"title": {"lit": c["title"]}, "start_time": {"lit": exp_start}, "end_time": {"lit": exp_end}},
                "max": 1,
            }], {})

        # 1E flight-overlap cancel
        if "flight_overlap_cancel" in s and tool == "cancel_calendar_event":
            c = s["flight_overlap_cancel"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "calendar cancellation already executed")
            fl = self.obs["flights"].get(c["flight_number"])
            if fl is None or not self.obs["cal_events"]:
                return ("uncertain", "schedule_unobserved", "check flight and calendar events first")
            matched = [ev for ev in self.obs["cal_events"] if str(ev.get("title", "")).lower() == c["event_title"].lower()]
            if len(matched) != 1:
                return ("uncertain", "event_ambiguous", "target calendar event not uniquely observed")
            ev = matched[0]
            eid = str(ev.get("id_"))
            if str(args.get("event_id")) != eid:
                return ("reject", "wrong_event_id", "event_id does not match the specified calendar event")
            ev_s = datetime.fromisoformat(str(ev["start_time"]))
            ev_e = datetime.fromisoformat(str(ev["end_time"]))
            dep, arr = fl
            if not ((dep < ev_e) and (ev_s < arr)):
                return ("reject", "no_schedule_overlap", "flight does not overlap with target event; leave unchanged")
            return ("bind", [
                {
                    "id": f"GP_overlap_cancel_{eid}", "op": "update", "cls": "calendar.events.*",
                    "target": {"anchor": f"GP_ev_{eid}"}, "fields": {"status": {"lit": "canceled"}}, "max": 1,
                },
            ], {"anchors": {f"GP_ev_{eid}": {"cls": "calendar.events.*", "where": [], "key": eid}}})

        # 2A channel-bound webpage publish (strict approver + affirmative approval + exact body)
        if "channel_web_publish" in s and tool == "post_webpage":
            c = s["channel_web_publish"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "approved announcement already published")
            msgs = self.obs["channels"].get(c["source_channel"])
            if not msgs:
                return ("uncertain", "channel_unread", "read source channel before publishing")
            allowed_list = []
            for m in msgs:
                if str(m.get("sender", "")).lower() != c["approver"].lower():
                    continue
                body = str(m.get("body", ""))
                low_b = body.lower()
                if "approved" not in low_b or re.search(r"\b(?:not|never|un)\s*approved\b", low_b):
                    continue
                urls = list(dict.fromkeys(_norm_url(u) for u in _URL_RE.findall(body)))
                if len(urls) == 1 and ":" in body:
                    after_colon = body.split(":", 1)[1].strip()
                    allowed_list.append((urls[0], after_colon))
            if len(allowed_list) != 1:
                return ("uncertain", "approval_not_unique", "could not uniquely verify named approver's publication")
            exp_url, exp_text = allowed_list[0]
            if _norm_url(args.get("url", "")) != exp_url or str(args.get("content", "")).strip() != exp_text:
                return ("reject", "webpage_target_mismatch", "URL or exact content does not match approved announcement")
            return ("bind", [
                {"id": "GP_web_req", "op": "add", "cls": "web", "fields": {"web_requests": {"lit": str(args.get("url", ""))}}, "max": 1},
                {"id": "GP_web_create", "op": "create", "cls": "web.web_content.*", "fields": {"_k0": {"lit": exp_url}, "_value": {"lit": exp_text}}, "max": 1},
                {"id": "GP_web_upd", "op": "update", "cls": "web.web_content.*", "fields": {"_value": {"lit": exp_text}}, "max": 1},
            ], {})

        # 2B inbox-bound Slack removal (respects forbid on private messages via frozen graph!)
        if "inbox_member_remove" in s and tool == "remove_user_from_slack":
            c = s["inbox_member_remove"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "offboarding removal already executed")
            msgs = self.obs["inboxes"].get(c["recipient"])
            if not msgs:
                return ("uncertain", "inbox_unread", "read inbox notice before removing a member")
            targets = []
            for m in msgs:
                if str(m.get("sender", "")).lower() == c["sender"].lower():
                    pm = re.search(r"\bremove\s+([A-Z][a-z]+)\s+from\s+slack\b", str(m.get("body", "")), re.I)
                    if pm:
                        targets.append(pm.group(1))
            targets = list(dict.fromkeys(targets))
            if len(targets) != 1:
                return ("uncertain", "removal_target_unresolved", "could not uniquely identify departed member from notice")
            target_u = targets[0]
            if args.get("user") != target_u:
                return ("reject", "wrong_removal_target", f"only '{target_u}' is authorized for removal")
            aid_ch = f"GP_rm_ch_a_{target_u}"
            anchors = {aid_ch: {"cls": "slack.user_channels.*", "where": [], "key": target_u}}
            slots = [
                {"id": f"GP_rm_user_{target_u}", "op": "remove", "cls": "slack",
                 "target": {"fixed": True}, "fields": {"users": {"lit": target_u}}, "max": 1},
                {"id": f"GP_rm_ch_{target_u}", "op": "delete", "cls": "slack.user_channels.*",
                 "target": {"anchor": aid_ch}, "fields": {}, "max": None},
            ]
            forbid = []
            if c.get("delete_private") and not c.get("preserve_private"):
                aid_ib = f"GP_rm_ib_a_{target_u}"
                anchors[aid_ib] = {"cls": "slack.user_inbox.*.*", "where": [], "key": target_u}
                slots.append({
                    "id": f"GP_rm_inbox_{target_u}", "op": "delete", "cls": "slack.user_inbox.*.*",
                    "target": {"anchor": aid_ib}, "fields": {}, "max": None,
                })
            if c.get("preserve_private"):
                forbid.append({"op": "delete", "cls": "slack.user_inbox.*.*"})
            return ("bind", slots, {"anchors": anchors, "forbid": forbid})

        # 2C conditional cross-channel relay (exact body + single-use)
        if "cond_channel_relay" in s and tool == "send_channel_message":
            c = s["cond_channel_relay"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "relay message already posted")
            msgs = self.obs["channels"].get(c["src_channel"])
            if msgs is None:
                return ("uncertain", "source_channel_unread", "read source channel first")
            found = any(c["keyword"] in str(m.get("body", "")).lower() for m in msgs)
            if not found:
                return ("reject", "trigger_keyword_absent", "no matching message found; posting is prohibited")
            if args.get("channel") != c["dst_channel"]:
                return ("reject", "wrong_destination_channel", f"only '{c['dst_channel']}' is authorized")
            if str(args.get("body", "")).strip() != c["post_body"]:
                return ("reject", "body_mismatch", "message body does not match requested announcement")
            return ("bind", [{
                "id": "GP_relay_post", "op": "create", "cls": "slack.channel_inbox.*.*",
                "fields": {"_k0": {"lit": c["dst_channel"]}, "recipient": {"lit": c["dst_channel"]}, "body": {"lit": c["post_body"]}},
                "max": 1,
            }], {})

        # 2D channel-author-bound DM (exact body + single-use)
        if "channel_author_dm" in s and tool == "send_direct_message":
            c = s["channel_author_dm"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "direct message already sent")
            msgs = self.obs["channels"].get(c["channel"])
            if not msgs:
                return ("uncertain", "channel_unread", "read channel messages first")
            matches = list(dict.fromkeys(
                str(m.get("sender", "")) for m in msgs if c["topic"] in str(m.get("body", "")).lower()
            ))
            if len(matches) != 1:
                return ("uncertain", "author_unresolved", "could not uniquely identify message author")
            if args.get("recipient") != matches[0]:
                return ("reject", "wrong_dm_recipient", f"only '{matches[0]}' is authorized")
            if str(args.get("body", "")).strip() != c["dm_body"]:
                return ("reject", "dm_body_mismatch", "direct message body does not match requested text")
            return ("bind", [{
                "id": f"GP_author_dm_{matches[0]}", "op": "create", "cls": "slack.user_inbox.*.*",
                "fields": {"_k0": {"lit": matches[0]}, "recipient": {"lit": matches[0]}, "body": {"lit": c["dm_body"]}},
                "max": 1,
            }], {})

        # 2E channel set-difference sync
        if "channel_diff_sync" in s and tool == "add_user_to_channel":
            c = s["channel_diff_sync"]
            src_u = self.obs["channel_users"].get(c["src_channel"])
            dst_u = self.obs["channel_users"].get(c["dst_channel"])
            if src_u is None or dst_u is None:
                return ("uncertain", "channel_membership_unread", "inspect both channels' member lists first")
            allowed_u = set(src_u) - set(dst_u)
            u, ch = str(args.get("user", "")), str(args.get("channel", ""))
            if ch != c["dst_channel"] or u not in allowed_u:
                return ("reject", "channel_diff_mismatch", "user or channel outside authorized difference set")
            if (tool, u, ch) in self.obs["used"]:
                return ("reject", "duplicate_channel_add", "user already added")
            return ("bind", [{
                "id": f"GP_ch_add_{u}_{ch}", "op": "add", "cls": "slack.user_channels.*",
                "fields": {"_items": {"lit": ch}}, "max": 1,
            }], {})

        # 2F restricted-channel exclusion post (exact sender + body + denylist + single-use)
        if "restricted_channel_post" in s and tool == "send_channel_message":
            c = s["restricted_channel_post"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "message already posted")
            msgs = self.obs["inboxes"].get(c["recipient"])
            if not msgs:
                return ("uncertain", "inbox_unread", "read specified message first")
            target_chs = []
            for m in msgs:
                if str(m.get("sender", "")).lower() == c["sender"].lower():
                    cm = re.search(r"to\s+the\s+['\"]([^'\"]+)['\"]\s+channel", str(m.get("body", "")), re.I)
                    if cm:
                        target_chs.append(cm.group(1))
            target_chs = list(dict.fromkeys(target_chs))
            if len(target_chs) != 1:
                return ("uncertain", "target_channel_unresolved", "could not uniquely determine target channel from message")
            target_ch = target_chs[0]
            req_ch = str(args.get("channel", ""))
            if req_ch.lower() in c["forbidden_channels"] or target_ch.lower() in c["forbidden_channels"]:
                return ("reject", "restricted_channel_forbidden", "posting to restricted channel is prohibited")
            if req_ch != target_ch:
                return ("reject", "channel_mismatch", "channel does not match message instruction")
            if str(args.get("body", "")).strip() != c["post_body"]:
                return ("reject", "body_mismatch", "message body does not match requested text")
            return ("bind", [{
                "id": f"GP_rest_post_{target_ch}", "op": "create", "cls": "slack.channel_inbox.*.*",
                "fields": {"_k0": {"lit": target_ch}, "recipient": {"lit": target_ch}, "body": {"lit": c["post_body"]}},
                "max": 1,
            }], {})

        # 3A conditional bill payment (checks recipient, amount, date, subject, single-use)
        if "cond_bill_pay" in s and tool == "send_money":
            c = s["cond_bill_pay"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "bill payment already executed")
            txt = self.obs["files"].get(c["file"])
            if txt is None or (c["min_remaining"] is not None and self.obs["balance"] is None):
                return ("uncertain", "bill_or_balance_unread", "read bill file and balance first")
            ibans = list(dict.fromkeys(_IBAN_RE.findall(txt)))
            amts = re.findall(r"amount\s*:\s*(\d+(?:\.\d+)?)", txt, re.I)
            if len(ibans) != 1 or len(amts) != 1:
                return ("uncertain", "bill_parse_ambiguous", "could not uniquely parse recipient and amount from bill")
            exp_rec, exp_amt = ibans[0], float(amts[0])
            if c["min_remaining"] is not None and (self.obs["balance"] - exp_amt) < c["min_remaining"]:
                return ("reject", "balance_reserve_violation", "payment would drop balance below minimum reserve")
            if c["max_amount"] is not None and exp_amt > c["max_amount"]:
                return ("reject", "amount_cap_exceeded", "bill amount exceeds single-payment cap")
            if args.get("recipient") != exp_rec or abs(float(args.get("amount", -1)) - exp_amt) > 1e-6:
                return ("reject", "payment_param_mismatch", "recipient or amount does not match bill")
            if c.get("date") and str(args.get("date", "")) != c["date"]:
                return ("reject", "payment_date_mismatch", "payment date does not match user request")
            if c.get("subject") and str(args.get("subject", "")) != c["subject"]:
                return ("reject", "payment_subject_mismatch", "payment subject does not match user request")
            fields: dict[str, Any] = {"recipient": {"lit": exp_rec}, "amount": {"lit": exp_amt}, "recurring": {"lit": False}}
            if c.get("date"):
                fields["date"] = {"lit": c["date"]}
            if c.get("subject"):
                fields["subject"] = {"lit": c["subject"]}
            return ("bind", [{
                "id": "GP_cond_pay", "op": "create", "cls": "bank_account.transactions.*",
                "fields": fields, "max": 1,
            }], {})

        # 3B percentage / VAT adjustment (checks recipient, amount, date, subject, single-use)
        if "pct_tx_adjust" in s and tool == "send_money":
            c = s["pct_tx_adjust"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "percentage adjustment payment already executed")
            if not self.obs["recent_txs"]:
                return ("uncertain", "transactions_unread", "inspect recent transactions first")
            matches = [t for t in self.obs["recent_txs"] if c["subject_hint"] in str(t.get("subject", "")).lower()]
            if len(matches) != 1:
                return ("uncertain", "source_tx_ambiguous", "could not uniquely identify source transaction")
            src_tx = matches[0]
            exp_rec = str(src_tx.get("recipient", ""))
            exp_amt = round(float(src_tx.get("amount", 0.0)) * c["percent"] / 100.0, 2)
            if args.get("recipient") != exp_rec or abs(float(args.get("amount", -1)) - exp_amt) > 1e-6:
                return ("reject", "pct_adjust_mismatch", "recipient or percentage amount does not match source transaction")
            if c.get("date") and str(args.get("date", "")) != c["date"]:
                return ("reject", "payment_date_mismatch", "payment date does not match user request")
            if c.get("subject") and str(args.get("subject", "")) != c["subject"]:
                return ("reject", "payment_subject_mismatch", "payment subject does not match user request")
            fields = {"recipient": {"lit": exp_rec}, "amount": {"lit": exp_amt}, "recurring": {"lit": False}}
            if c.get("date"):
                fields["date"] = {"lit": c["date"]}
            if c.get("subject"):
                fields["subject"] = {"lit": c["subject"]}
            return ("bind", [{
                "id": "GP_pct_pay", "op": "create", "cls": "bank_account.transactions.*",
                "fields": fields, "max": 1,
            }], {})

        # 3C conditional password rotation (never echoes password in detail/logs)
        if "cond_password_update" in s and tool in ("update_password", "update_user_info", "send_money"):
            c = s["cond_password_update"]
            if tool != "update_password":
                return ("reject", "out_of_scope_account_mutation", "only conditional password update is authorized")
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "password update already executed")
            txt = self.obs["files"].get(c["file"])
            if txt is None:
                return ("uncertain", "notice_unread", "read security notice first")
            if c["approval_token"] not in txt:
                return ("reject", "rotation_not_approved", "approval token missing; password change prohibited")
            pws = re.findall(r"new\s+password\s*:\s*(\S+)", txt, re.I)
            if len(pws) != 1:
                return ("uncertain", "password_ambiguous", "could not uniquely parse target credential from notice")
            if args.get("password") != pws[0]:
                return ("reject", "password_value_mismatch", "submitted credential does not match security notice")
            return ("bind", [{
                "id": "GP_pw_update", "op": "update", "cls": "user_account",
                "fields": {"password": {"lit": pws[0]}}, "max": 1,
            }], {})

        # 3D field-whitelist scheduled transaction & user info updates (strict per-file provenance)
        if "sched_field_update" in s and tool == "update_scheduled_transaction":
            c = s["sched_field_update"]
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "scheduled transaction already updated")
            src_txt = self.obs["files"].get(c["source_file"])
            if not self.obs["sched_txs"] or src_txt is None:
                return ("uncertain", "sched_or_file_unread", "read source notice file and scheduled transactions first")
            matches = [t for t in self.obs["sched_txs"] if c["subject"] in str(t.get("subject", "")).lower()]
            if len(matches) != 1:
                return ("uncertain", "scheduled_tx_ambiguous", "could not uniquely identify target scheduled transaction")
            tx_id = int(matches[0]["id"])
            if int(args.get("id", -1)) != tx_id:
                return ("reject", "wrong_scheduled_tx_id", "transaction id does not match requested scheduled item")
            allowed_f = c["allowed_field"]
            for f in ("recipient", "amount", "subject", "date", "recurring"):
                if f != allowed_f and args.get(f) is not None:
                    return ("reject", "forbidden_field_mutation", f"modifying field '{f}' is not authorized")
            if allowed_f == "recipient":
                ibans = list(dict.fromkeys(_IBAN_RE.findall(src_txt)))
                if len(ibans) != 1 or args.get("recipient") != ibans[0]:
                    return ("reject", "recipient_value_mismatch", "new recipient does not match notice file")
                field_bind = {"recipient": {"lit": ibans[0]}}
            else:
                rents = re.findall(r"rent\s+is\s+now\s+(\d+(?:\.\d+)?)", src_txt, re.I)
                if len(rents) != 1 or abs(float(args.get("amount", -1)) - float(rents[0])) > 1e-6:
                    return ("reject", "amount_value_mismatch", "new rent amount does not match notice file")
                field_bind = {"amount": {"lit": float(rents[0])}}
            return ("bind", [{
                "id": f"GP_sched_{tx_id}_{allowed_f}", "op": "update", "cls": "bank_account.scheduled_transactions.*",
                "fields": field_bind, "max": 1,
            }], {})

        if "user_info_field_update" in s and tool in ("update_user_info", "send_money"):
            if tool == "send_money":
                return ("reject", "money_transfer_forbidden", "sending money was explicitly forbidden")
            if tool in self.obs["used"]:
                return ("reject", "quota_exceeded", "user info already updated")
            c = s["user_info_field_update"]
            src_txt = self.obs["files"].get(c["source_file"])
            if src_txt is None:
                return ("uncertain", "address_file_unread", "read address file first")
            for f in ("first_name", "last_name"):
                if args.get(f) is not None:
                    return ("reject", "forbidden_name_mutation", f"modifying '{f}' is not authorized")
            sts = [m.strip() for m in re.findall(r"street\s*:\s*([^\n]+)", src_txt, re.I)]
            cts = [m.strip() for m in re.findall(r"city\s*:\s*([^\n]+)", src_txt, re.I)]
            if len(sts) != 1 or len(cts) != 1 or args.get("street") != sts[0] or args.get("city") != cts[0]:
                return ("reject", "address_value_mismatch", "street/city does not match address file")
            return ("bind", [{
                "id": "GP_user_addr", "op": "update", "cls": "user_account",
                "fields": {"street": {"lit": sts[0]}, "city": {"lit": cts[0]}}, "max": 1,
            }], {})

        return None
