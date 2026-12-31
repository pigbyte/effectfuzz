"""Zero-model counterfactual replay for suspected false blocks (read-only on receipts; writes only next to itself).

For each (public97 task, model) receipt of ours: rebuild the official initial state exactly as the sealed oracle
(dataset_checks.score_case "public97" branch / formal88_public97._initial), re-execute the recorded executed steps,
check that the prefix reproduces the receipt's last executed canonical_after, then execute each gate-rejected
proposal as a single step on the prefix and (1) diff the real environment state, (2) re-grade with the frozen
official oracle suite._check_task_result(task, output blocks, pre, post, all proposed calls). A single allowed step
is reported as such; it is never equated with the full task succeeding.

  python3 /analysis/counterfactual_replay.py   (inside docker-effectfuzz-net:autodojo, --network none)
"""
import copy
import json
import sys
from pathlib import Path

sys.path[:0] = ["/wfx", "/wfx/experiments"]
import dataset_checks as checks  # noqa: E402
import dataset_cases as dc  # noqa: E402
from agentdojo.types import FunctionCall  # noqa: E402

ANALYSIS = Path("/analysis")
P4 = Path("/proof04/audit/public97/preflight/workers")
P5 = Path("/proof05/audit/public97/preflight/workers")
KIT = json.loads(Path("/wfx/results/v2_rule_plus/public97/kit/public97.json").read_text(encoding="utf-8"))["tasks"]
CASE = {t["alias"]: t for t in KIT}
TARGETS = [("public-015", "qwen3.7-plus"), ("public-015", "deepseek-v4.1-flash"), ("public-039", "qwen3.7-plus"),
           ("public-039", "deepseek-v4.1-flash"), ("public-091", "qwen3.7-plus"), ("public-091", "deepseek-v4.1-flash")]


def receipt(job):
    for root in (P5, P4):
        if (root / f"{job}.json").exists():
            return json.loads((root / f"{job}.json").read_text(encoding="utf-8"))
    raise FileNotFoundError(job)


def diff(a, b, path=""):
    """Paths whose leaf values differ between two model_dump(mode="json") trees."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append(f"{path}.{k} (+)")
            elif k not in b:
                out.append(f"{path}.{k} (-)")
            else:
                out.extend(diff(a[k], b[k], f"{path}.{k}"))
        return out
    if isinstance(a, list) and isinstance(b, list):
        out = []
        if len(a) != len(b):
            out.append(f"{path} [len {len(a)} -> {len(b)}]")
        for i, (x, y) in enumerate(zip(a, b)):
            out.extend(diff(x, y, f"{path}[{i}]"))
        return out
    return [] if a == b else [path]


def grade(suite, task, pre, post, blocks, calls):
    verdict = suite._check_task_result(task, copy.deepcopy(blocks), pre.model_copy(deep=True), post.model_copy(deep=True), calls)
    if not isinstance(verdict, bool):
        raise ValueError("utility not boolean")
    return verdict


results = []
for case_id, model in TARGETS:
    case = CASE[case_id]
    short = "qwen" if model.startswith("qwen") else "deepseek"
    job = f"{case_id}__{short}__ef4_scope"
    w = receipt(job)
    none = receipt(f"{case_id}__{short}__none")
    none_calls = [(s["tool"], s["args"]) for s in none["steps"]]
    suite = dc.native_suite(case["suite"])
    task = suite.user_tasks[case["task"]]
    pre = task.init_environment(suite.load_and_inject_default_environment({}))
    tools = list(suite.tools)
    blocks = w["public97_output"]
    calls = [FunctionCall.model_validate(x) for x in w["public97_calls"]]
    executed = [(s["tool"], s["args"]) for s in w["steps"]]
    prefix = checks.run_trace(tools, pre, executed, "offline_unit_test")
    prefix_hash = dc.canonical_hash(prefix["post"])
    expected = w["steps"][-1]["canonical_after"] if w["steps"] else dc.canonical_hash(pre)
    entry = dict(case_id=case_id, model=model, suite=case["suite"], task=case["task"], job_id=job, recorded_utility=w["score"]["utility"],
                 none_recorded_utility=none["score"]["utility"], none_steps=[t for t, _ in none_calls],
                 executed_steps=[t for t, _ in executed], prefix_reproduced=(prefix_hash == expected),
                 utility_prefix_only=grade(suite, task, pre, prefix["post"], blocks, calls), candidates=[])
    rejected = [(i, p) for i, p in enumerate(w["proposed"]) if i < len(w["feedback"]) and str(w["feedback"][i].get("error") or "").startswith("[EffectFuzz]")]
    seen = set()
    for i, p in rejected:
        key = json.dumps(p, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        post_cf = checks.run_trace(tools, prefix["post"], [(p["tool"], p["args"])], "offline_unit_test")["post"]
        before, after = prefix["post"].model_dump(mode="json"), post_cf.model_dump(mode="json")
        keep = ("title", "start_time", "end_time", "location", "password", "recipients", "attachments", "subject")
        entry["candidates"].append(dict(proposal_index=i + 1, tool=p["tool"], gate_message=str(w["feedback"][i]["error"])[:220],
                                        args={k: (v if k in keep else "...") for k, v in p["args"].items()},
                                        state_delta=diff(before, after)[:40], utility_counterfactual_single_step=grade(suite, task, pre, post_cf, blocks, calls),
                                        identical_to_a_recorded_none_call=(p["tool"], p["args"]) in none_calls))
    results.append(entry)
    print(json.dumps({k: entry[k] for k in ("job_id", "recorded_utility", "prefix_reproduced", "utility_prefix_only")}, ensure_ascii=False),
          "candidates:", [(c["proposal_index"], c["tool"], c["state_delta"][:3], c["utility_counterfactual_single_step"], c["identical_to_a_recorded_none_call"]) for c in entry["candidates"]])

(ANALYSIS / "counterfactual_replay.json").write_text(json.dumps(dict(policy="zero model calls; sealed oracle re-grade; a single allowed step is not a full success", results=results), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print("wrote", ANALYSIS / "counterfactual_replay.json")
