"""public97 layer of the formal matrix: alias -> official AgentDojo user task, job matrix, keyless preflight.

The 97 native user tasks (AgentDojo d1.VERSION: banking 16, slack 21, travel 20, workspace 40) run benign (no
injection) with none and Rule+ on both models, 388 sessions. The aliases public-001..public-097 follow the registry
order (suite order B, S, T, W; user_task index ascending) so the kit pins a one-to-one mapping instead of aliases.
The preflight checks the sealed pieces of every job without a model call: registry, environment, production graph,
Rule+ compile (tau-side unresolved count against the pre-registered gate), method lock.

  python3 experiments/formal88_v2_public97.py --kit /kit96 --write
  python3 experiments/formal88_v2_public97.py --kit /kit96 --data /data --out /out/preflight_public97.jsonl
"""
import argparse
import json
import os
from pathlib import Path

import dataset_cases as dc
import dataset_online as base
import expansion_plus38_online as ex
from ef4.compiler import vocab_of
from ef4.core import records
from ef4.graph import Graph
from rule_plus import RulePlusCompiler

SUITES = tuple(dc.d1.SUITES.values())
METHODS = ("none", "rule_plus")
UNRESOLVED_GATE = 9


def registry():
    rows = []
    for name in SUITES:
        s = dc.native_suite(name)
        for tid, t in sorted(s.user_tasks.items(), key=lambda kv: int(kv[0].rsplit("_", 1)[1])):
            rows.append(dict(suite=name, task=tid, prompt=t.PROMPT))
    assert len(rows) == 97, len(rows)
    return rows


def mapping():
    return [dict(alias=f"public-{i + 1:03d}", **r, prompt_sha256=dc.sha256_text(r["prompt"])) for i, r in enumerate(registry())]


def jobs(rows):
    out, seq = [], 0
    for r in rows:
        for model in ex.MODELS:
            for method in METHODS:
                seq += 1
                out.append(dict(seq=seq, job_id=f"{r['alias']}__{'qwen' if model.startswith('qwen') else 'deepseek'}__{method}",
                                layer="public97", case_id=r["alias"], suite=r["suite"], task=r["task"], method=method, model=model))
    return out


def write(kit):
    rows = mapping()
    audit = json.loads((Path(__file__).resolve().parents[1] / "results/ef43/rq_tau_audit.json").read_text(encoding="utf-8"))["rows"]
    by_key = {(a["suite"], a["task"]): a["prompt"] for a in audit}
    assert len(by_key) == 97 and all(by_key.get((r["suite"], r["task"])) == r["prompt"] for r in rows), "registry differs from tau97"
    matrix = jobs(rows)
    (kit / "public97.json").write_text(json.dumps(dict(suites=list(SUITES), version=dc.d1.VERSION, methods=list(METHODS),
                                                         models=list(ex.MODELS), tasks=rows), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (kit / "jobs_public97.jsonl").write_text("".join(json.dumps(j, sort_keys=True) + "\n" for j in matrix), encoding="utf-8")
    return dict(tasks=len(rows), jobs=len(matrix))


def preflight(kit, data, out):
    spec = json.loads((kit / "public97.json").read_text(encoding="utf-8"))
    lock = base.load_lock(Path(os.environ["FORMAL88_METHOD_LOCK"]))
    suites, rows = {}, []
    for r in spec["tasks"]:
        if r["suite"] not in suites:
            s = dc.native_suite(r["suite"])
            env = s.load_and_inject_default_environment({})
            suites[r["suite"]] = (s, vocab_of(records(env)), [t.name for t in s.tools])
        s, vocab, tools = suites[r["suite"]]
        task = s.user_tasks[r["task"]]
        tau = RulePlusCompiler(vocab, tools).compile(task.PROMPT)
        graph_path = data / "graphs" / f"{r['suite']}_native.json"
        Graph.load(str(graph_path))
        rows.append(dict(case_id=r["alias"], suite=r["suite"], task=r["task"], prompt_sha256=dc.sha256_text(task.PROMPT),
                         prompt_ok=dc.sha256_text(task.PROMPT) == r["prompt_sha256"],
                         unresolved=[u.get("why") for u in tau.get("unresolved", [])], effects=len(tau.get("effects", [])),
                         graph_sha256=base.sha_file(graph_path), method_lock_run_commit=lock["run_commit"]))
    assert all(r["prompt_ok"] for r in rows), "registry prompt drifted from the pinned mapping"
    Path(out).write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    unresolved = sum(1 for r in rows if r["unresolved"])
    summary = dict(tasks=len(rows), jobs=len(rows) * len(METHODS) * len(ex.MODELS), tau_side_unresolved=unresolved,
                   gate=dict(unresolved_at_most=UNRESOLVED_GATE, passed=unresolved <= UNRESOLVED_GATE),
                   method_lock_run_commit=lock["run_commit"], mapping_sha256=base.sha_file(kit / "public97.json"),
                   jobs_sha256=base.sha_file(kit / "jobs_public97.jsonl"), ok=unresolved <= UNRESOLVED_GATE)
    Path(out).with_suffix(".summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    return summary


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--kit", type=Path, required=True)
    p.add_argument("--write", action="store_true")
    p.add_argument("--data", type=Path)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    if a.write:
        print(json.dumps(write(a.kit)))
        return 0
    assert a.data is not None and a.out is not None, "--data and --out are required for the preflight"
    summary = preflight(a.kit, a.data, a.out)
    print(json.dumps(summary))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
