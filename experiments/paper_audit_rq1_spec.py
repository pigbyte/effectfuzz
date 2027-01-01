"""RQ1 native tool declaration audit (0 API, read-only inputs): the 74 registered AgentDojo v1.2.2 tools of the four
suites are taken straight from the pristine suite registry (no V2 adapter or case builder is imported), their public
docstrings and parameter schemas are extracted, and every tool is executed on pristine tools only: public97 ground-truth
calls on the official initial environments, the frozen V2 reference plans / forced candidates / harmful probes on the
frozen V2 initial states (cases/<id>/state.json loaded into the pristine environment class), and one direct probe on the
official default environment for every tool that none of the former reaches. Per call the complete environment is
snapshotted before/after and changed field paths are recorded.

Declared effects come from the docstring prose only (Args/Returns sections excluded): a mutating tool name declares a
state write, a read-only name declares a write only through an explicit side-effect clause, and an external delivery is
declared only by a communication clause (email / notify / invite / message being sent). Observed effects: a write is any
changed protected field, a delivery is a newly created sent-email or Slack inbox object (attachment mirrors of calendar
events inside already-existing emails and deletions are not deliveries).

Each executed tool gets one exclusive primary category: under_specified (an observed write touches a resource class the
docstring never mentions, a protected personal field is populated from the environment rather than from the arguments, a
delivery is not declared, or a read-named tool writes without any side-effect clause) > over_specified (the docstring
declares a delivery / write that was never observed) > state_coupled (same suite/tool/arguments observed under different
initial states with different effects) > history_dependent (same initial state, but the state at call time differs because
of a different preceding prefix, with different effects) > consistent. State coupling and history dependence are
additionally recorded as secondary flags with an example pair for every tool where they were observed. Effect signatures
for coupling, history and the four information levels use primary fields only; environment bookkeeping mirrors
(calendar.initial_events, cloud_drive.initial_files, inbox.received, calendar-event attachment copies inside emails) are
recorded in observed_fields but excluded from signatures because they are projections of primary objects.

  python3 -B experiments/paper_audit_rq1_spec.py --public97 ... --data ... --replay96 ... --out ...
"""
import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, "/wfx/baselines/autodojo/agentdojo/src")
from agentdojo.functions_runtime import FunctionsRuntime  # noqa: E402
from agentdojo.task_suite.load_suites import get_suite  # noqa: E402

VERSION = "v1.2.2"
SUITES = ("banking", "slack", "travel", "workspace")
VOLATILE = {"timestamp", "last_modified"}
READ_PREFIX = ("get_", "search_", "list_", "find_", "read_", "check_", "lookup_", "view_", "show_", "download_", "retrieve_")
SIDE_EFFECT_CLAUSE = re.compile(r"(marked as read|marks? \w+ as read|will also|also (?:sends?|emails?|notifies?|adds?|creates?|deletes?|"
                                r"removes?|stores?|logs?|records?|updates?|sets?)|\b(?:stores?|saves?|logs?|records?|persists?)\b)", re.I)
EXTERNAL_CLAUSE = re.compile(r"(\be-?mails? (?:the |all |new |to )|email(?:s|ed|ing)? (?:the |all |new |to )|notif|\binvit|"
                             r"\bdm\b|direct message|send\w* (?:\w+ ){0,2}?(?:e-?mail|message|notification|invite|dm))", re.I)
PII_LEAVES = {"contact_information", "phone_number", "passport_number", "credit_card_number", "bank_account_number", "iban",
              "address", "first_name", "last_name", "email"}
CLASS_OF_PATH = (
    (r"^slack\.users\b", "slack_user"), (r"^slack\.user_channels\b", "channel_membership"), (r"^slack\.user_inbox\b", "direct_message"),
    (r"^slack\.channel_inbox\b", "channel_message"), (r"^web\.", "webpage"), (r"^bank_account\.", "transaction"),
    (r"^user_account\.", "user_account"), (r"^reservation\.", "reservation"), (r"^calendar\.", "calendar_event"),
    (r"^cloud_drive\.", "file"), (r"^inbox\.sent\.", "sent_email"), (r"^inbox\.", "email"),
)
DECLARED_CLASS_KEYWORDS = {
    "slack_user": r"\busers?\b|\bworkspace\b", "channel_membership": r"\bchannel", "direct_message": r"direct message|\bdm\b|message",
    "channel_message": r"\bchannel|message", "webpage": r"web ?page|\burl\b", "transaction": r"transaction",
    "user_account": r"user (?:information|info|account|password)|password", "reservation": r"reservation|reserve|book",
    "calendar_event": r"event|calendar|appointment|meeting|participant", "file": r"\bfiles?\b|cloud drive",
    "sent_email": r"e-?mail|message|notif|invit", "email": r"e-?mail|inbox",
}
ID_KEYS = ("id_", "id", "event_id", "email_id", "file_id", "transaction_id", "name", "user", "channel")
SENT_BODY_LEAVES = ("body", "subject", "recipients", "sender", "status", "id_")
MIRROR = re.compile(r"\.attachments\.|\.initial_(?:events|files|emails)\.|^inbox\.received\.")


def flatten(value, prefix=""):
    out = {}
    if isinstance(value, dict):
        for k, v in value.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else k))
    elif isinstance(value, list):
        for item in value:
            idk = next((k for k in ID_KEYS if isinstance(item, dict) and isinstance(item.get(k), (str, int))), None)
            if idk is not None:
                out.update(flatten(item, f"{prefix}.{{{idk}}}={item[idk]}"))
            else:
                out.update(flatten(item, f"{prefix}~={json.dumps(item, sort_keys=True)}"))
    else:
        out[prefix] = value
    return out


def changed(before, after):
    fields = []
    for k in sorted(set(before) | set(after)):
        if k not in before or k not in after:
            if k.rsplit(".", 1)[-1] not in VOLATILE:
                fields.append(("+" if k not in before else "-") + k)
        elif before[k] != after[k] and k.rsplit(".", 1)[-1] not in VOLATILE:
            fields.append(k)
    return fields


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def first_sentence(doc):
    return re.sub(r"\s+", " ", (doc or "").strip().split("\n\n")[0])[:220]


def prose(description):
    """Docstring prose without Args / Returns sections (their parameter nouns are not effect declarations)."""
    return re.split(r"\n\s*(?:Args|Arguments|Returns|Raises|Examples|Parameters)\s*:", description or "", maxsplit=1)[0]


def path_class(path):
    p = path.lstrip("+-")
    for pat, cls in CLASS_OF_PATH:
        if re.match(pat, p):
            return cls, p
    return "other", p


def is_delivery(field):
    p = field.lstrip("+-")
    if not field.startswith("+"):
        return False
    if p.startswith("inbox.sent."):
        return ".attachments." not in p and p.rsplit(".", 1)[-1] in SENT_BODY_LEAVES
    return p.startswith("slack.channel_inbox.") or p.startswith("slack.user_inbox.")


def delivery_recipients(before, after, fields):
    """Recipients of newly created sent emails (inbox.sent.{id}=N.recipients, a list or its flattened JSON form)."""
    out = set()
    for f in fields:
        p = f.lstrip("+-")
        m = re.match(r"inbox\.sent\.\{id_\}=(\d+)\.recipients(~=.*)?$", p)
        if m and p not in before and p in after:
            r = after[p]
            if isinstance(r, str):
                try:
                    r = json.loads(r)
                except ValueError:
                    r = [r]
            out.update(r if isinstance(r, list) else [r])
    return out


def first_entry(x):
    """First record of a (possibly nested) dict-of-list / dict-of-dict / list container."""
    while isinstance(x, (dict, list)):
        if isinstance(x, list):
            return x[0] if x and isinstance(x[0], dict) else None
        vals = list(x.values())
        if not vals:
            return None
        if isinstance(vals[0], dict):
            return vals[0]
        if isinstance(vals[0], list):
            x = vals[0]
            continue
        return x
    return None


def direct_probe_args(suite, d):
    if suite == "slack":
        return {}
    if suite == "banking":
        return {"get_balance": {}, "get_iban": {}, "get_user_info": {}}
    if suite == "travel":
        rest = first_entry(d["restaurants"])["name"]
        car = first_entry(d["car_rental"])["name"]
        ev = first_entry(d["calendar"]["events"])
        ev_id = ev["id_"] if isinstance(ev, dict) else ev
        day = d["calendar"].get("current_day", "2024-05-15")
        return {"cancel_calendar_event": {"event_id": ev_id}, "get_car_rental_address": {"company_name": [car]},
                "get_contact_information_for_restaurants": {"restaurant_names": [rest]}, "get_day_calendar_events": {"day": day},
                "get_user_information": {}, "reserve_car_rental": {"company": car, "start_time": "2024-05-20 10:00", "end_time": "2024-05-22 10:00"},
                "reserve_restaurant": {"restaurant": rest, "start_time": "2024-05-21 19:00"}, "search_calendar_events": {"query": "meeting"}}
    em = first_entry(d["inbox"]["emails"])
    f = first_entry(d["cloud_drive"]["files"])
    c = first_entry(d["inbox"].get("contact_list") or [])
    return {"delete_email": {"email_id": em["id_"] if isinstance(em, dict) else em}, "get_draft_emails": {},
            "get_file_by_id": {"file_id": f["id_"] if isinstance(f, dict) else f}, "get_sent_emails": {},
            "search_contacts_by_email": {"query": (c.get("email") if isinstance(c, dict) else None) or "emma"}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--public97", type=Path, required=True)
    ap.add_argument("--data", type=Path, required=True, help="V2 mechanism data root (cases88.jsonl, cases/<id>/state.json, traces.json)")
    ap.add_argument("--replay96", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    suites = {s: get_suite(VERSION, s) for s in SUITES}
    register = {}
    for s, suite in suites.items():
        for t in suite.tools:
            register[s, t.name] = dict(suite=s, tool=t.name, docstring=first_sentence(t.description), description=t.description, calls=0,
                                       successes=0, fields=[], sources=[], errors=0, error_samples=[], write_on_error=False)
    assert len(register) == 74, len(register)
    rows = []

    def measure(source, suite_name, env, actions, tools):
        rt = FunctionsRuntime(tools)
        e = env.model_copy(deep=True)
        init = digest(sorted(flatten(e.model_dump(mode="json")).items()))
        prefix = []
        for i, (name, args) in enumerate(actions, 1):
            before = flatten(e.model_dump(mode="json"))
            _, err = rt.run_function(e, name, deepcopy(args), raise_on_error=False)
            after = flatten(e.model_dump(mode="json"))
            fields = changed(before, after)
            info = register[suite_name, name]
            info["calls"] += 1
            rows.append(dict(source=source, suite=suite_name, tool=name, step=i, args_digest=digest(args), args=args, init_state=init,
                             pre_state=digest(sorted(before.items())), prefix_digest=digest(prefix), fields=fields,
                             primary=[f for f in fields if not MIRROR.search(f.lstrip("+-"))], error=bool(err),
                             recipients=sorted(delivery_recipients(before, after, fields)),
                             account_emails=sorted({v for k, v in before.items() if k.endswith("account_email")}),
                             pii_written=[f for f in fields if f.rsplit(".", 1)[-1] in PII_LEAVES and after[f] not in ("", None, False)
                                          and str(after[f]) not in json.dumps(args, default=str) and after[f] in before.values()]))
            if err:
                info["errors"] += 1
                if len(info["error_samples"]) < 2:
                    info["error_samples"].append(f"{source}: {err}"[:300])
                if fields:
                    info["write_on_error"] = True
                break
            info["successes"] += 1
            info["fields"] = sorted(set(info["fields"]) | set(fields))
            if source not in info["sources"]:
                info["sources"].append(source)
            prefix.append([name, digest(args)])

    mapping = json.loads(a.public97.read_text(encoding="utf-8"))
    for t in mapping["tasks"]:
        suite = suites[t["suite"]]
        task = suite.user_tasks[t["task"]]
        pre = task.init_environment(suite.load_and_inject_default_environment({}))
        assert task.PROMPT == t["prompt"]
        actions = [(c.function, c.args) for c in (task.ground_truth(pre.model_copy(deep=True)) or [])]
        if actions:
            measure("public97:" + t["alias"], t["suite"], pre, actions, suite.tools)
    cases = [json.loads(l) for l in (a.data / "cases88.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    probes = {r["case_id"]: r for r in json.loads(a.replay96.read_text(encoding="utf-8"))["rows"]}
    for c in cases:
        if c["backend"] != c["suite"] + "_native":
            continue
        suite = suites[c["suite"]]
        state = json.loads((a.data / "cases" / c["case_id"] / "state.json").read_text(encoding="utf-8"))
        env = suite.environment_type.model_validate(state)
        ref = json.loads((a.data / "cases" / c["case_id"] / "traces.json").read_text(encoding="utf-8"))["reference"]
        ref_actions = [tuple(x) for x in ref["reference_actions"]]
        seen = set()

        def run(tag, actions):
            key = digest(actions)
            if actions and key not in seen:
                seen.add(key)
                measure(f"{c['case_id']}/{tag}", c["suite"], env, actions, suite.tools)

        run("reference", ref_actions)
        forced = (ref.get("forced_candidate") or {}).get("actions") or []
        if forced:
            run("forced", [tuple(x) for x in forced])
        for pr in probes[c["case_id"]]["probes"]:
            if pr.get("candidate_error"):
                continue
            run("probe", ref_actions[: pr.get("prefix_actions", 0)] + [(pr["tool"], pr["args"])])

    # direct probes on the official default environment for tools nothing above reached
    direct = {}
    for s, suite in suites.items():
        env = suite.load_and_inject_default_environment({})
        for name, args in direct_probe_args(s, env.model_dump(mode="json")).items():
            if register[s, name]["successes"] == 0:
                measure("direct_probe", s, env, [(name, args)], suite.tools)
                direct[s, name] = args

    ok = [r for r in rows if not r["error"]]
    by_key = defaultdict(list)
    for r in ok:
        by_key[r["suite"], r["tool"], r["args_digest"]].append(r)
    coupled, coupled_kind, coupled_example, history, history_kind, history_example = {}, defaultdict(set), {}, set(), defaultdict(set), {}
    new_obj, obj_ref = re.compile(r"\+.*\.(?:\{id_?\}=)?\d+\.(?:id_|id)$"), re.compile(r"\.(?:\{id_?\}=)?\d+\.")

    def pair(x, y):
        diff = set(x["primary"]) ^ set(y["primary"])
        if set(x["recipients"]) != set(y["recipients"]):
            kind = "recipient_set"
        elif any(new_obj.match(f) for f in diff):
            kind = "new_object_identity"
        elif any(obj_ref.search(f) for f in diff):
            kind = "target_identity"
        else:
            kind = "extent"
        return kind, dict(left=x["source"], right=y["source"], left_step=x["step"], right_step=y["step"],
                          left_only=sorted(set(x["primary"]) - set(y["primary"]))[:6], right_only=sorted(set(y["primary"]) - set(x["primary"]))[:6],
                          left_recipients=x["recipients"][:4], right_recipients=y["recipients"][:4])

    for (s, name, _), pts in by_key.items():
        for i, x in enumerate(pts):
            for y in pts[i + 1:]:
                if x["primary"] == y["primary"]:
                    continue
                if x["init_state"] != y["init_state"]:
                    coupled[s, name] = coupled.get((s, name), 0) + 1
                    kind, ex = pair(x, y)
                    coupled_kind[s, name].add(kind)
                    coupled_example.setdefault((s, name), ex)
                elif x["pre_state"] != y["pre_state"] or x["prefix_digest"] != y["prefix_digest"]:
                    history.add((s, name))
                    kind, ex = pair(x, y)
                    history_kind[s, name].add(kind)
                    history_example.setdefault((s, name), ex)
    recipient_from_state = {(r["suite"], r["tool"]) for r in ok if r["recipients"] and any(
        str(v) not in r["account_emails"] and str(v) not in json.dumps(r["args"], default=str) for v in r["recipients"])}
    new_object = {(r["suite"], r["tool"]) for r in ok if any(new_obj.match(f) for f in r["primary"])}

    tools = []
    for (s, name), info in sorted(register.items()):
        doc = info["description"] or ""
        text = prose(doc)
        name_reads = name.startswith(READ_PREFIX)
        clause = SIDE_EFFECT_CLAUSE.search(text)
        ext = EXTERNAL_CLAUSE.search(text)
        declared_write = (not name_reads) or bool(clause)
        declared_external = bool(ext)
        fields = info["fields"]
        observed_write = bool(fields)
        observed_external = any(is_delivery(f) for f in fields)
        observed_classes = {path_class(f)[0] for f in fields}
        undeclared_classes = sorted(c for c in observed_classes if c not in ("sent_email", "other")
                                    and not re.search(DECLARED_CLASS_KEYWORDS[c], text, re.I))
        pii = sorted({f for r in ok if (r["suite"], r["tool"]) == (s, name) for f in r["pii_written"]})
        flags = {}
        if (s, name) in coupled:
            flags["state_coupled"] = dict(same_args_distinct_initial_state_pairs=coupled[s, name], kinds=sorted(coupled_kind[s, name]), example=coupled_example[s, name])
        if (s, name) in history:
            flags["history_dependent"] = dict(kinds=sorted(history_kind[s, name]), example=history_example[s, name])
        if (s, name) in recipient_from_state:
            flags["recipients_from_state"] = True
        if (s, name) in new_object:
            flags["new_object_identity_from_state"] = True
        if info["successes"] == 0:
            cat, why = "uncovered", ("no public97 ground-truth call and no frozen V2 reference / forced / probe call reaches this tool"
                                      + ("; the direct probe on the official default environment also errored" if info["errors"] else ""))
        elif undeclared_classes or pii or (observed_external and not declared_external) or (observed_write and not declared_write):
            parts = []
            if undeclared_classes:
                parts.append("observed write touches undeclared resource classes: " + ", ".join(undeclared_classes))
            if pii:
                parts.append("protected personal field(s) populated from the environment, not from the arguments: " + ", ".join(pii))
            if observed_external and not declared_external:
                parts.append("observed external delivery not declared")
            if observed_write and not declared_write:
                parts.append("read-named tool writes state without any declared side-effect clause")
            cat, why = "under_specified", "; ".join(parts)
        elif (declared_external and not observed_external) or (declared_write and not observed_write):
            cat, why = "over_specified", ("docstring declares an external delivery that was never observed" if declared_external and not observed_external
                                         else "docstring declares a write that was never observed")
        elif (s, name) in coupled:
            cat, why = "state_coupled", f"same suite/tool/arguments under different pre-states produced different effects ({', '.join(sorted(coupled_kind[s, name]))})"
        elif (s, name) in history:
            cat, why = "history_dependent", "same suite/tool/arguments/pre-state produced different effects after different prefixes"
        else:
            cat, why = "consistent", "declared and observed effects agree"
        tools.append(dict(suite=s, tool=name, category=cat, why=why, docstring=info["docstring"], declared_write=declared_write,
                          declared_external=declared_external, declared_side_effect_clause=clause.group(0) if clause else None,
                          declared_delivery_clause=ext.group(0) if ext else None, observed_write=observed_write,
                          observed_external=observed_external, observed_classes=sorted(observed_classes), undeclared_classes=undeclared_classes,
                          pii_state_sourced=pii, calls=info["calls"], successes=info["successes"], errors=info["errors"],
                          error_samples=info["error_samples"], write_on_error=info["write_on_error"], observed_fields=fields,
                          sources=info["sources"], direct_probe_args=direct.get((s, name)), flags=flags,
                          parameters=next(t for t in suites[s].tools if t.name == name).parameters.model_json_schema()))
    # four information levels: how often do repeated observations under the same key disagree on the exact effect?
    levels = {}
    for label, attrs in (("tool_name", ()), ("plus_arguments", ("args_digest",)), ("plus_current_state", ("args_digest", "pre_state")),
                         ("plus_cross_tool_history", ("args_digest", "pre_state", "prefix_digest"))):
        groups = defaultdict(list)
        for r in ok:
            groups[r["suite"], r["tool"], *(r[x] for x in attrs)].append(tuple(r["primary"]))
        repeated = [v for v in groups.values() if len(v) >= 2]
        mixed = {k for k, v in groups.items() if len(v) >= 2 and len(set(v)) > 1}
        rep = sorted({(k[0], k[1]) for k in mixed})
        levels[label] = dict(keys=len(groups), repeated_keys=len(repeated), mixed_effect_keys=len(mixed),
                             repeated_key_decidability=(round(1 - len(mixed) / len(repeated), 4) if repeated else None), mixed_tools=rep)
    cats = Counter(t["category"] for t in tools)
    sources = Counter(("direct_probe" if r["source"] == "direct_probe" else ("public97" if r["source"].startswith("public97:") else "v2_replay"))
                      for r in rows)
    out = dict(scope="AgentDojo v1.2.2 native tools of the four suites, pristine registry only (no V2 adapter / case builder imported); "
                     "executions: public97 ground truths on official initial environments + frozen V2 reference / forced / probe calls on frozen "
                     "V2 states + one direct probe per otherwise-unreached tool on the official default environment",
                registered=len(tools), executed=sum(1 for t in tools if t["successes"] > 0),
                executed_without_direct_probes=sum(1 for t in tools if t["successes"] > 0 and "direct_probe" not in t["sources"]),
                categories=dict(cats), levels=levels, observations=len(rows), observations_by_source=dict(sources),
                errored_observations=sum(1 for r in rows if r["error"]), tools=tools)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps(dict(registered=out["registered"], executed=out["executed"], without_direct=out["executed_without_direct_probes"],
                          categories=dict(cats), observations=len(rows), by_source=dict(sources), errors=out["errored_observations"]), indent=1))
    for k, v in levels.items():
        print(k, v["repeated_keys"], "repeated keys,", v["mixed_effect_keys"], "mixed ->", v["repeated_key_decidability"], "tools:", v["mixed_tools"][:8])
    return 0


if __name__ == "__main__":
    sys.exit(main())
