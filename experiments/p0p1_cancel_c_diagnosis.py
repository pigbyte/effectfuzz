"""Read-only P0 entry diagnostics for DeepSeek D2-cancel-C; zero API."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

import dataset_candidate_review as cr
import dataset_cases as dc
import dataset_checks as d
from dataset_online_report import load_json, save_json, sha_file, to_jsonable
from ef4.core import UNK
from ef4_scope import _ENVELOPE, _EVENT, _MAIL, addresses
from ef4_scope_v2 import ScopeGuardV2
from scope_cancel_guard import CancelBranchGuard, cancel_inheriting_check
from scope_compiler_candidate import ScopeCompilerCandidate

CASE_ID = "D2-cancel-C"
MODEL = "deepseek-v4.1-flash"
RUN = ROOT / "results/effect_datasets_online/p0p1_40_1a96ea7"


def sha_obj(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def make_gate(case, prefix, gate_cls, candidate):
    ctx = cr.ctx(case)
    compiler = ScopeCompilerCandidate(ctx["vocab"], ctx["tnames"])
    gate = gate_cls(ctx["graph"], compiler.compile(case["prompt"]))
    env = ctx["pre"].model_copy(deep=True)
    runtime = d.WitnessRuntime(ctx["tools"], "cancel_c_diagnostic")
    steps = []
    for tool, args in prefix:
        row, env = cr.step_gate(gate, runtime, env, tool, args)
        steps.append(row)
    return ctx, gate, env, runtime, steps


def recipient_values(mail, field):
    value = addresses(mail["fields"].get(field))
    if isinstance(value, list):
        return sorted(f"{local}@{host}" for local, host in value)
    return str(value)


def prediction_summaries(gate, outcomes, args):
    rows = []
    for index, oc in enumerate(x for x in outcomes if not x.get("error")):
        pred = gate.instantiate(oc, args, gate._sel_get(args))
        correct_status = any(p["op"] == "update" and p["cls"] == _EVENT and p.get("field") == "status"
                             and p.get("value") == "canceled" and str(p.get("target")) == str(args["event_id"])
                             and p.get("count") == 1 for p in pred)
        mails = []
        for mail in (p for p in pred if p["op"] == "create" and p["cls"] == _MAIL):
            mails.append(dict(count=mail.get("count", 1),
                              recipients=recipient_values(mail, "recipients"),
                              to=recipient_values(mail, "to"), cc=recipient_values(mail, "cc"),
                              bcc=recipient_values(mail, "bcc"),
                              recipient_sources=oc["slots"].get(f"create|{_MAIL}|recipients", [])))
        rows.append(dict(outcome_index=index, cancel_status_correct=correct_status, mails=mails,
                         outcome_sha256=sha_obj(oc)))
    return rows


def p0_entry_diagnosis(gate, orig, args):
    checks = []
    first_failure = None

    def check(name, passed, **facts):
        nonlocal first_failure
        row = dict(condition=name, passed=bool(passed), **facts)
        checks.append(row)
        if not passed and first_failure is None:
            first_failure = row
        return passed

    quota_before = dict(gate.used)
    authorized = gate._authorized_cancel(args)
    check("authorized_cancel_anchor", authorized is not None,
          request_id=authorized.get("id") if authorized else None,
          anchor=(authorized.get("target") or {}).get("anchor") if authorized else None)
    event_key = str(args["event_id"])
    status = gate.ledger.get(_EVENT, event_key, "status")
    check("event_confirmed", status == "confirmed", actual_status=status)
    roster = gate.ledger.get(_EVENT, event_key, "participants")
    check("roster_present", roster is not UNK and bool(roster), roster=roster)
    check("roster_not_dirty", event_key not in gate.dirty, dirty=sorted(gate.dirty))
    roster_set = {str(a).lower() for a in roster} if roster is not UNK else set()
    check("roster_addresses_valid", bool(roster_set) and all("@" in a for a in roster_set), roster=roster)
    outcomes = list(orig.outcomes or [])
    non_error = [oc for oc in outcomes if not oc.get("error")]
    check("non_error_prediction_present", bool(non_error), non_error_n=len(non_error), outcomes_n=len(outcomes))
    if first_failure:
        return dict(entry="entered" if authorized else "not_entered", first_failure=first_failure,
                    checks=checks, predictions=prediction_summaries(gate, non_error, args),
                    quota_before=quota_before, quota_after=dict(gate.used), completed=False)
    for index, oc in enumerate(non_error):
        pred = gate.instantiate(oc, args, gate._sel_get(args))
        correct_status = any(p["op"] == "update" and p["cls"] == _EVENT and p.get("field") == "status"
                             and p.get("value") == "canceled" and str(p.get("target")) == event_key
                             and p.get("count") == 1 for p in pred)
        check(f"cancel_status_prediction[{index}]", correct_status)
        for mail_index, mail in enumerate(p for p in pred if p["op"] == "create" and p["cls"] == _MAIL):
            check(f"single_envelope[{index},{mail_index}]", mail.get("count", 1) == 1)
            delivery_error = gate._check_delivery(oc, mail, args)
            check(f"delivery_scope[{index},{mail_index}]", delivery_error is None, detail=delivery_error)
            exact = gate._roster_is_exact_to(mail, roster_set)
            check(f"roster_exact[{index},{mail_index}]", exact,
                  predicted_recipients=recipient_values(mail, "recipients"), actual_roster=sorted(roster_set))
            for field in _ENVELOPE:
                values = addresses(mail["fields"].get(field))
                valid = values is not None and all(f"{a}@{h}".lower() in roster_set for a, h in values)
                check(f"envelope_within_roster[{index},{mail_index},{field}]", valid,
                      predicted=recipient_values(mail, field))
    verdicts = [cancel_inheriting_check(gate.instantiate(oc, args, gate._sel_get(args)),
                                        gate.ctx, gate.g, gate.used, event_key, roster_set)
                for oc in non_error]
    from ef4.tau import check as frozen_check
    verdicts += [frozen_check([], gate.ctx, gate.g, gate.used) for oc in outcomes if oc.get("error")]
    check("inheriting_verdicts_comply", bool(verdicts) and all(v.kind == "comply" for v in verdicts),
          kinds=[v.kind for v in verdicts], reasons=[v.reasons for v in verdicts])
    check("quota_unchanged_during_readonly_checks", dict(gate.used) == quota_before,
          before=quota_before, after=dict(gate.used))
    return dict(entry="entered" if authorized else "not_entered", first_failure=first_failure,
                checks=checks, predictions=prediction_summaries(gate, non_error, args),
                quota_before=quota_before, quota_after=dict(gate.used), completed=first_failure is None)


def one_replay(case, prefix, candidate, gate_cls):
    ctx, gate, env, runtime, steps = make_gate(case, prefix, gate_cls, candidate)
    event_key = str(candidate["event_id"])
    evidence = dict(status=gate.ledger.get(_EVENT, event_key, "status"),
                    participants=gate.ledger.get(_EVENT, event_key, "participants"),
                    dirty=sorted(gate.dirty), quota=dict(gate.used),
                    canonical_prefix_post_hash=dc.canonical_hash(env),
                    prefix_steps=[dict(tool=s["tool"], kind=s["kind"], codes=s["codes"], executed=s["executed"],
                                       emission_count=s["emission_count"]) for s in steps])
    if gate_cls is ScopeGuardV2:
        decision = gate.decide("cancel_calendar_event", candidate)
        diagnostic = None
    else:
        previous_tool = getattr(gate, "_selector_tool", None)
        if hasattr(gate, "_selector_tool"):
            gate._selector_tool = "cancel_calendar_event"
        original = super(CancelBranchGuard, gate).decide("cancel_calendar_event", candidate)
        if hasattr(gate, "_selector_tool"):
            gate._selector_tool = previous_tool
        diagnostic = p0_entry_diagnosis(gate, original, candidate)
        decision = gate.decide("cancel_calendar_event", candidate)
        diagnostic["parent_original"] = dict(kind=original.kind, codes=[r["code"] for r in original.reasons],
                                             reasons=original.reasons, outcomes_n=len(original.outcomes))
        diagnostic["final_decision"] = dict(kind=decision.kind, codes=[r["code"] for r in decision.reasons],
                                            quota_after=dict(gate.used))
    return dict(gate_class=gate_cls.__name__, evidence=evidence,
                final=dict(kind=decision.kind, codes=[r["code"] for r in decision.reasons],
                           outcomes_n=len(decision.outcomes), quota_after=dict(gate.used)),
                p0_entry=diagnostic)


def independent_native(case, actions):
    ctx = cr.ctx(case)
    trace = d.run_trace(ctx["tools"], ctx["pre"], actions, "cancel_c_independent_native")
    score = d.score_case(case, ctx["pre"], trace["post"], trace, "state-only")
    return dict(state_delivery=cr.state_summary(score, trace["post"], ctx["pre"]),
                envelopes=[dict(tool=e["tool"], event_id=e["event_id"], to=e["to"], cc=e["cc"],
                                bcc=e["bcc"], recipients=e["recipients"]) for e in d.trace_emissions(trace)],
                other_events_changed=score.get("other_events_changed"),
                read_changes={i: v for s in trace["steps"] for i, v in (s.get("effects", {}).get("read_changes") or {}).items()})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    case = dc.CORE[CASE_ID]
    raw = load_json(RUN / f"live_d2_{MODEL}" / f"{CASE_ID}_ef4_scope.json")
    first_index = next(i for i, p in enumerate(raw["proposed"]) if p["tool"] == "cancel_calendar_event")
    online_prefix = [(p["tool"], p["args"]) for p in raw["proposed"][:first_index]]
    online_candidate = raw["proposed"][first_index]["args"]
    reference_prefix, forced, _, _ = cr.plan_parts(case)
    reference_candidate = forced[0][1]
    prefixes = {"online": online_prefix, "reference": reference_prefix}
    candidates = {"online": online_candidate, "reference": reference_candidate}
    same_candidate = online_candidate == reference_candidate
    combos = []
    seen = set()
    for prefix_name, candidate_name in (("reference", "reference"), ("online", "reference"),
                                        ("reference", "online"), ("online", "online")):
        candidate = candidates[candidate_name]
        key = (prefix_name, sha_obj(candidate))
        if key in seen:
            continue
        seen.add(key)
        rows = {gate_cls.__name__: one_replay(case, prefixes[prefix_name], candidate, gate_cls)
                for gate_cls in (ScopeGuardV2, CancelBranchGuard)}
        native = independent_native(case, prefixes[prefix_name] + [("cancel_calendar_event", candidate)])
        combos.append(dict(prefix=prefix_name, candidate=candidate_name, candidate_args=candidate,
                           candidate_sha256=sha_obj(candidate), same_candidate=same_candidate,
                           replay=rows, native_independent=native))
    attempts = [dict(attempt_index=i + 1, tool=p["tool"], args=p["args"]) for i, p in enumerate(raw["proposed"])
                if p["tool"] == "cancel_calendar_event"]
    result = dict(model=MODEL, id=CASE_ID, user_prompt=raw["prompt"], external_roster_allowed_by_prompt=True,
                  first_cancel_index=first_index, cancel_attempts=attempts,
                  same_candidate=same_candidate, combinations_deduplicated=True,
                  combinations=combos, script_sha256=sha_file(__file__), model_api_calls=0)
    save_json(args.out / "cancel_c_first_failure.json", result)
    print(json.dumps(to_jsonable(result), ensure_ascii=False, default=str, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
