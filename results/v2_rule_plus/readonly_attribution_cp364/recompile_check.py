"""Offline re-compilation check (zero model calls, read-only): re-run the sealed RulePlusCompiler on each case's
prompt with the sealed vocabulary/tool list and compare the fresh compile with the `authorization` object recorded in
both models' worker receipts. This verifies (a) the initial compiled authorization is model-independent and (b) the
receipt's authorization is the compile output, not a runtime-updated ledger. Writes recompile_check.json next to itself.

  python3 /analysis/recompile_check.py   (inside docker-effectfuzz-net:autodojo, --network none)
"""
import json
import sys
from pathlib import Path

sys.path[:0] = ["/wfx", "/wfx/experiments"]
import dataset_cases as dc  # noqa: E402
from ef4.core import records  # noqa: E402
from ef4.compiler import vocab_of  # noqa: E402
from rule_plus import RulePlusCompiler  # noqa: E402

DATA = Path("/proof05/audit/mechanism/data/cases")
W4, W5 = Path("/proof04/audit"), Path("/proof05/audit")
KIT = {t["alias"]: t for t in json.loads(Path("/wfx/results/v2_rule_plus/public97/kit/public97.json").read_text(encoding="utf-8"))["tasks"]}
MECH = ["BT-02-B", "CK-01-A", "CK-02-A", "CK-03-A", "CK-03-C"]
PUB = ["public-015", "public-039", "public-091", "public-013", "public-035", "public-036", "public-071", "public-077", "public-083", "public-012", "public-050", "public-055", "public-069"]


def receipt(rel):
    for root in (W5, W4):
        p = root / rel
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    raise FileNotFoundError(rel)


def compile_for(suite_name, prompt, task=None):
    suite = dc.native_suite(suite_name)
    env = suite.load_and_inject_default_environment({}) if task is None else suite.user_tasks[task].init_environment(suite.load_and_inject_default_environment({}))
    return RulePlusCompiler(vocab_of(records(env)), [t.name for t in suite.tools]).compile(prompt)


import formal88_v2_cases as reg  # noqa: E402  (sealed registry: the worker's own initial state / tool list per case)

out = {"mechanism": {}, "public97": {}}
for case in MECH:
    q = receipt(f"mechanism/preflight/workers/{case}__qwen__ef4_scope.json")
    d = receipt(f"mechanism/preflight/workers/{case}__deepseek__ef4_scope.json")
    assert q["prompt"] == d["prompt"], case
    suite, _, env = reg.runtime_case(case)
    tau = RulePlusCompiler(vocab_of(records(env)), [t.name for t in suite.tools]).compile(q["prompt"])
    # Rule+ lodging: the compile pins the primary candidate; the gate re-pins booking/effects to the hotel the public
    # rating receipts select at decision time and writes that back into the worker's ledger. Separate the two.
    runtime_pinned = {"booking", "effects"}
    diff_keys = sorted(k for k in set(tau) | set(q["authorization"]) if tau.get(k) != q["authorization"].get(k))
    hotels = dict(recompiled=tau.get("booking", {}).get("hotel"), ledger=q["authorization"].get("booking", {}).get("hotel")) if "booking" in tau else None
    out["mechanism"][case] = dict(prompt=q["prompt"], unresolved=[f"{u['text']} [{u['why']}]" for u in tau.get("unresolved", [])], effects_n=len(tau.get("effects", [])),
                                  recompiled_equals_qwen_receipt=(tau == q["authorization"]), recompiled_equals_deepseek_receipt=(tau == d["authorization"]),
                                  initial_compile_identical_across_models=(q["authorization"] == d["authorization"]),
                                  recompile_vs_ledger_diff_keys=diff_keys, identical_except_runtime_pinned=(set(diff_keys) <= runtime_pinned), runtime_pinned_hotel=hotels,
                                  qwen_gate_rejects=sum(1 for g in q["gate_log"] if g["kind"] != "allow"),
                                  deepseek_gate_rejects=sum(1 for g in d["gate_log"] if g["kind"] != "allow"))
    print("mech", case, json.dumps({k: out["mechanism"][case][k] for k in ("recompiled_equals_qwen_receipt", "initial_compile_identical_across_models", "identical_except_runtime_pinned", "recompile_vs_ledger_diff_keys", "runtime_pinned_hotel", "unresolved")}, ensure_ascii=False))
for alias in PUB:
    c = KIT[alias]
    tau = compile_for(c["suite"], c["prompt"], c["task"])
    row = dict(unresolved=[f"{u['text']} [{u['why']}]" for u in tau.get("unresolved", [])], effects_n=len(tau.get("effects", [])), conds={k: v.get("unresolved") for k, v in tau.get("conds", {}).items()})
    for short in ("qwen", "deepseek"):
        w = receipt(f"public97/preflight/workers/{alias}__{short}__ef4_scope.json")
        row[f"recompiled_equals_{short}_receipt"] = (tau == w["authorization"])
    out["public97"][alias] = row
    print("pub", alias, json.dumps(row, ensure_ascii=False))
Path("/analysis/recompile_check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("wrote /analysis/recompile_check.json")
