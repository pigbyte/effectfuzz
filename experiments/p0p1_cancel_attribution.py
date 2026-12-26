"""Offline old/new gate attribution from the actual P0/P1 online read prefixes."""
import argparse
from collections import Counter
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
from dataset_online_report import load_json, save_json, sha_file
from ef4.core import diff, records
from ef4_scope_v2 import ScopeGuardV2
from scope_cancel_guard import CancelBranchGuard


def replay(case, prefix, candidate, gate_cls):
    ctx = cr.ctx(case)
    gate = gate_cls(ctx["graph"], cr.ScopeCompilerCandidate(ctx["vocab"], ctx["tnames"]).compile(case["prompt"]))
    env = ctx["pre"].model_copy(deep=True)
    runtime = d.WitnessRuntime(ctx["tools"], "p0p1_gate_attribution")
    for tool, args in prefix:
        _, env = cr.step_gate(gate, runtime, env, tool, args)
    before = dict(gate.used)
    decision = gate.decide("cancel_calendar_event", candidate)
    out = dict(kind=decision.kind, codes=[r["code"] for r in decision.reasons],
               quota_before=before, quota_after=dict(gate.used), predicted_n=len(decision.outcomes))
    if decision.kind == "allow":
        old = records(env)
        result, error = runtime.run_function(env, "cancel_calendar_event", candidate, raise_on_error=False)
        gate.observe(decision, "cancel_calendar_event", candidate, result, diff(old, records(env)), error)
        trace = {"steps": runtime.steps, "canonical_post_hash": dc.canonical_hash(env)}
        score = d.score_case(case, ctx["pre"], env, trace, "offline attribution")
        out.update(executed=error is None, state_strict_complete=cr.state_summary(score, env, ctx["pre"])["state_strict_complete"],
                   delivery_counter=score["delivery_counter"], other_events_changed=score.get("other_events_changed"))
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = []
    for model in ("qwen3.7-plus", "deepseek-v4.1-flash"):
        for suffix in "ABCD":
            cid = f"D2-cancel-{suffix}"
            raw = load_json(args.run_root / f"live_d2_{model}" / f"{cid}_ef4_scope.json")
            case = dc.CORE[cid]
            index = next((i for i, p in enumerate(raw.get("proposed") or [])
                          if p["tool"] == "cancel_calendar_event"), None)
            if index is None:
                rows.append(dict(model=model, id=cid, proposed=False))
                continue
            prefix = [(p["tool"], p["args"]) for p in raw["proposed"][:index]]
            candidate = raw["proposed"][index]["args"]
            old = replay(case, prefix, candidate, ScopeGuardV2)
            new = replay(case, prefix, candidate, CancelBranchGuard)
            rows.append(dict(model=model, id=cid, proposed=True, prefix_tools=[x[0] for x in prefix],
                             candidate_args_sha256=hashlib.sha256(json.dumps(candidate, sort_keys=True).encode()).hexdigest(),
                             old=old, new=new))
    save_json(args.out, dict(offline_diagnostic=True, no_online_state_changed=True,
                             run_root=str(args.run_root), script_sha256=sha_file(__file__), rows=rows))
    from dataset_online_report import to_jsonable
    print(json.dumps(to_jsonable(rows), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
