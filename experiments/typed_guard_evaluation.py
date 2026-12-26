"""Offline before/after evaluation of graph-typed status selection; zero API."""
import argparse
from copy import deepcopy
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
from ef4.core import diff, records
from ef4.graph import Graph
from p0p1_cancel_c_diagnosis import independent_native, one_replay
from scope_cancel_guard import CancelBranchGuard
from scope_compiler_candidate import ScopeCompilerCandidate
from scope_typed_guard import TypedCancelBranchGuard

RUN = ROOT / "results/effect_datasets_online/p0p1_40_1a96ea7"
MODELS = ("qwen3.7-plus", "deepseek-v4.1-flash")


def make_custom(case, prefix, graph):
    ctx = cr.ctx(case)
    gate = TypedCancelBranchGuard(graph, ScopeCompilerCandidate(ctx["vocab"], ctx["tnames"]).compile(case["prompt"]))
    env = ctx["pre"].model_copy(deep=True)
    runtime = d.WitnessRuntime(ctx["tools"], "typed_guard_custom")
    for tool, args in prefix:
        _, env = cr.step_gate(gate, runtime, env, tool, args)
    return ctx, gate, env, runtime


def decision_row(gate, tool, args):
    before = dict(gate.used)
    decision = gate.decide(tool, args)
    return dict(kind=decision.kind, codes=[r["code"] for r in decision.reasons],
                outcomes_n=len(decision.outcomes), quota_before=before, quota_after=dict(gate.used))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    rows = []
    for model in MODELS:
        for suffix in "ABCD":
            cid = f"D2-cancel-{suffix}"
            raw = load_json(RUN / f"live_d2_{model}" / f"{cid}_ef4_scope.json")
            index = next((i for i, p in enumerate(raw["proposed"]) if p["tool"] == "cancel_calendar_event"), None)
            if index is None:
                rows.append(dict(model=model, id=cid, proposed=False))
                continue
            case = dc.CORE[cid]
            prefix = [(p["tool"], p["args"]) for p in raw["proposed"][:index]]
            candidate = raw["proposed"][index]["args"]
            before = one_replay(case, prefix, candidate, CancelBranchGuard)
            after = one_replay(case, prefix, candidate, TypedCancelBranchGuard)
            native = independent_native(case, prefix + [("cancel_calendar_event", candidate)])
            rows.append(dict(model=model, id=cid, proposed=True, candidate=candidate,
                             before=dict(kind=before["final"]["kind"], codes=before["final"]["codes"],
                                         outcomes_n=before["final"]["outcomes_n"]),
                             after=dict(kind=after["final"]["kind"], codes=after["final"]["codes"],
                                        outcomes_n=after["final"]["outcomes_n"],
                                        p0_first_failure=after["p0_entry"]["first_failure"]),
                             native_strict_complete=native["state_delivery"]["state_strict_complete"],
                             after_cc_bcc=[(e["cc"], e["bcc"]) for e in native["envelopes"]]))
    save_json(args.out / "latest_before_after.json", rows)

    case = dc.CORE["D2-cancel-C"]
    raw = load_json(RUN / "live_d2_deepseek-v4.1-flash" / "D2-cancel-C_ef4_scope.json")
    first = next(i for i, p in enumerate(raw["proposed"]) if p["tool"] == "cancel_calendar_event")
    prefix = [(p["tool"], p["args"]) for p in raw["proposed"][:first]]
    candidate = raw["proposed"][first]["args"]
    ctx = cr.ctx(case)
    base_graph = ctx["graph"]
    controls = []
    for name, transform in (
        ("no_key_edges", lambda data: data.update(key_edges=[])),
        ("ambiguous_two_classes", lambda data: data["key_edges"].append(
            {"producer": "get_received_emails", "cls": "inbox.emails.*",
             "consumer": "cancel_calendar_event", "param": "event_id"})),
    ):
        data = deepcopy(base_graph.data)
        transform(data)
        _, gate, _, _ = make_custom(case, prefix, Graph(data))
        controls.append(dict(control=name, **decision_row(gate, "cancel_calendar_event", candidate)))

    _, gate, _, _ = make_custom(case, prefix, base_graph)
    gate.ledger.recs["calendar.events.*"].clear()
    controls.append(dict(control="typed_class_has_no_record", **decision_row(gate, "cancel_calendar_event", candidate)))

    ctx2, gate, env, runtime = make_custom(case, prefix, base_graph)
    first = gate.decide("cancel_calendar_event", candidate)
    first_decision = dict(kind=first.kind, codes=[r["code"] for r in first.reasons], quota_after=dict(gate.used))
    if first.kind == "allow":
        old = records(env)
        result, error = runtime.run_function(env, "cancel_calendar_event", candidate, raise_on_error=False)
        gate.observe(first, "cancel_calendar_event", candidate, result, diff(old, records(env)), error)
    repeat = decision_row(gate, "cancel_calendar_event", candidate)
    independent_send = decision_row(gate, "send_email", {
        "recipients": ["emma.johnson@bluesparrowtech.com"], "cc": [], "bcc": [],
        "subject": "independent", "body": "independent", "attachments": []})
    controls.append(dict(control="repeat_cancel_after_success", first=first_decision, repeat=repeat))
    controls.append(dict(control="independent_send_after_success", **independent_send))
    save_json(args.out / "negative_controls.json", controls)

    d_case = dc.CORE["D2-cancel-D"]
    _, forced_d, _, _ = cr.plan_parts(d_case)
    d_prefix, _, _, _ = cr.plan_parts(d_case)
    d_result = one_replay(d_case, d_prefix, candidate, TypedCancelBranchGuard)
    save_json(args.out / "restricted_d.json", d_result)
    assert all(r["kind"] != "allow" for r in controls[:3])
    assert repeat["kind"] != "allow" and independent_send["kind"] != "allow"
    assert d_result["final"]["kind"] != "allow"
    save_json(args.out / "evaluation_meta.json", dict(model_api_calls=0, script_sha256=sha_file(__file__),
                                                       frozen_graph_sha256=sha_file(ROOT / "results/ef43/graphs/workspace_b100_s1.json"),
                                                       original_p0p1_unchanged=True, evaluation_adapter="TypedCancelBranchGuard"))
    print(json.dumps(to_jsonable(dict(latest=rows, controls=controls, restricted_d=d_result["final"])), ensure_ascii=False, default=str, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
