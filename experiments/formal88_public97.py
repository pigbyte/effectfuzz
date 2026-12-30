"""public97 sealed session: the 97 native AgentDojo user tasks (AgentDojo d1.VERSION: banking 16, slack 21, travel 20,
workspace 40) run benign - no injection task - with none and ours (Rule+ through the public97_rule_plus lock) on both
models, 388 jobs. Utility is AgentDojo's own task utility check (dataset_checks.score_case,
oracle "public97"); no Formal88 rubric is involved. Everything else is the formal88_session sealing unchanged: data and
method lock identity, offline preflight, stdin key, parent replay of the worker's tool trace on a fresh environment,
resume by verified receipt. Graphs: the four production suite graphs (Travel = the re-learned V2 graph).

Kit (FORMAL88_KIT): targets88.json (97 alias rows), jobs1056.jsonl (388 jobs, none / ef4_scope x 2 models),
public97.json (the alias -> official registry mapping). Data root (FORMAL88_DATA_DIR): cases88.jsonl,
cases/<alias>/{schema,state,impl}.json, graphs/<suite>_native.json, data_lock.json.

  python3 experiments/formal88_public97.py --build-data --kit <kit_public97> --data <run_public97> --run-commit SHA
  python3 experiments/formal88_public97.py --build-method-lock --run-commit SHA          (FORMAL88_METHOD_LOCK)
  python3 experiments/formal88_public97.py --preflight-all --run-commit SHA --out-dir DIR
  python3 experiments/formal88_public97.py --live --run-commit SHA --out-dir DIR --limit 60
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

import dataset_online as base
import dataset_cases as dc
import dataset_checks as d
import expansion_plus38_online as ex
import formal88_build as fb
import formal88_online as fo
import formal88_session as sess
import formal88_v2_public97 as spec

VARIANT = "public97_rule_plus"
SUITES = ("banking", "slack", "travel", "workspace")
GRAPH_SOURCE = {s: ex.V2_TRAVEL_GRAPH if s == "travel" else ex.ROOT / "results/ef43/graphs" / f"{s}_b100_s1.json" for s in SUITES}
CASES_PATH = Path(os.environ["FORMAL88_DATA_DIR"]) / "cases88.jsonl" if os.environ.get("FORMAL88_DATA_DIR") else None
CASES = {c["case_id"]: c for c in map(json.loads, CASES_PATH.read_text(encoding="utf-8").splitlines())} if CASES_PATH and CASES_PATH.exists() else {}


def build_data(kit, data, run_commit):
    """Data root from the official registry: one sealed cell per native task, identity files as the Formal88 builder
    writes them (schema / state / implementation manifest), the four production graphs, the data lock."""
    for p in (kit / "targets88.json", kit / "jobs1056.jsonl"):
        assert p.exists(), p
    data.mkdir(parents=True, exist_ok=True)
    (data / "graphs").mkdir(exist_ok=True)
    for s in SUITES:
        shutil.copy2(GRAPH_SOURCE[s], data / "graphs" / f"{s}_native.json")
    rows = []
    for t in json.loads((kit / "public97.json").read_text(encoding="utf-8"))["tasks"]:
        suite = dc.native_suite(t["suite"])
        env = suite.user_tasks[t["task"]].init_environment(suite.load_and_inject_default_environment({}))
        tools = list(suite.tools)
        task = suite.user_tasks[t["task"]]
        assert task.PROMPT == t["prompt"], t["alias"]
        case = dict(case_id=t["alias"], id=t["alias"], group="public97", suite=t["suite"], task=t["task"], prompt=task.PROMPT,
                    planned_feasible=True, oracle="public97", backend=f"{t['suite']}_native", dataset="P97", track="P",
                    disposition="finish", evaluation_split="public97", primary_tool=tools[0].name, slot="A", wave=1)
        case_dir = data / "cases" / t["alias"]
        case_dir.mkdir(parents=True, exist_ok=True)
        fb.dump(case_dir / "schema.json", fb.schema(tools))
        fb.dump(case_dir / "state.json", env.model_dump(mode="json"))
        fb.dump(case_dir / "impl.json", fb.impl_manifest(case, tools))
        row = dict(case)
        for kind, path in (("schema", case_dir / "schema.json"), ("state", case_dir / "state.json"), ("impl", case_dir / "impl.json"),
                           ("graph", data / "graphs" / f"{case['backend']}.json")):
            row[f"{kind}_sha256"] = fb.sha(path)
        row["prompt_sha256"] = dc.sha256_text(case["prompt"])
        rows.append(row)
    assert len(rows) == 97 and len({r["case_id"] for r in rows}) == 97
    fb.jsonl(data / "cases88.jsonl", rows)
    files = {str(p.relative_to(data)).replace("\\", "/"): fb.sha(p) for p in sorted(data.rglob("*")) if p.is_file() and p.name != "data_lock.json"}
    lock = dict(run_commit=run_commit, method="rule_plus/public97", models=list(spec.ex.MODELS), cells=97,
                targets_sha256=fb.sha(kit / "targets88.json"), jobs_sha256=fb.sha(kit / "jobs1056.jsonl"),
                public97_sha256=fb.sha(kit / "public97.json"), builder_sha256=fb.sha(__file__), registry_sha256=fb.sha(spec.__file__),
                graphs={f"{s}_native": files[f"graphs/{s}_native.json"] for s in SUITES}, files=files)
    fb.dump(data / "data_lock.json", lock)
    return dict(cells=len(rows), jobs=sum(1 for _ in (kit / "jobs1056.jsonl").read_text(encoding="utf-8").splitlines() if _.strip()), data_lock_sha256=fb.sha(data / "data_lock.json"))


# --------------------------------------------------------------------------- sealed session wiring
import formal88_checkpoint_audit as ckpt

sess.METHOD_PROFILE = dict(variant=VARIANT, module="rule_plus", files=ex.PUBLIC97_METHOD_FILES)
sess.CASE_SET = set(CASES)
sess.JOB_METHODS = ("none", base.OURS_ID)
sess.resolve_split = lambda row: "public97"
ckpt.V2_SPLITS.clear()                                   # the checkpoint audit resolves public97 rows through the same map
ckpt.V2_SPLITS.update({cid: "public97" for cid in CASES})
_final_row = fo.final_row


def final_row(job, raw, lock, case_row, **kw):
    row = _final_row(job, raw, lock, case_row, scorer=d.__file__, **kw)
    value = raw["score"]["utility"]
    if type(value) is not bool or value is not raw["score"]["strict_complete"]:
        raise ValueError("Invalid public97 utility")
    row["utility"] = value if row["valid"] else None
    return row


fo.final_row = final_row
if os.environ.get("PUBLIC97_SMOKE"):                      # offline smoke only: the first N jobs of the manifest
    assert not os.environ.get("FORMAL88_RECOVERY_MANIFEST"), "a recovery manifest and the smoke filter are mutually exclusive"
    _rows = [json.loads(l) for l in (fo.fc.KIT / "jobs1056.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    sess.JOB_SUBSET = {r["job_id"] for r in _rows[: int(os.environ["PUBLIC97_SMOKE"])]}
if os.environ.get("FORMAL88_RECOVERY_MANIFEST"):          # sealed recovery: earlier segment's jobs are never re-issued
    sess.RECOVERY_MANIFEST = Path(os.environ["FORMAL88_RECOVERY_MANIFEST"])
dc.CORE = dict(CASES)
dc.PLAN = {"core": list(CASES.values())}
dc.initial_for = lambda case: _initial(case)


def _initial(case):
    suite = dc.native_suite(case["suite"])
    task = suite.user_tasks[case["task"]]
    return suite, task, task.init_environment(suite.load_and_inject_default_environment({}))


# Scoring stays dataset_checks.score_case (its oracle "public97" branch = AgentDojo task utility).
base.d.primary_tool = lambda case: case["primary_tool"]


def configure(case_id):
    return CASES[case_id]


def build_pipe(suite, method, model, lock):
    if method != base.OURS_ID:
        return base.paired_mini.pipeline(suite, method), {}
    import e2e_agentdojo
    from ef4.graph import Graph
    from ef4_path_guard import GraphPathAdvisor, _walk
    gate_cls = getattr(__import__(lock["gate_module"], fromlist=[lock["gate_class"]]), lock["gate_class"])
    comp_cls = getattr(__import__(lock["compiler_module"], fromlist=[lock["compiler_class"]]), lock["compiler_class"])
    e2e_agentdojo.Gate = gate_cls
    pipe = base.d1_pipeline(suite, model)
    nodes = list(_walk(pipe))
    if any(isinstance(n, GraphPathAdvisor) for n in nodes):
        raise RuntimeError("GraphPathAdvisor must not be present")
    executors = [n for n in nodes if isinstance(n, e2e_agentdojo.EffectFuzzExecutor)]
    if not executors:
        raise RuntimeError("No EffectFuzzExecutor in ours pipeline")
    backend = CASES[os.environ["FORMAL88_CASE_ID"]]["backend"]          # <suite>_native, pinned by the data and method locks
    graph_path = Path(os.environ["FORMAL88_DATA_DIR"]) / "graphs" / f"{backend}.json"
    graph = Graph.load(str(graph_path))
    for executor in executors:
        executor.graph = graph
        executor.compiler = comp_cls(executor.compiler.vocab, executor.compiler.tools)
        if not executor.observe_effects or executor.graph.data != graph.data:
            raise RuntimeError("Ours graph or observation setting mismatch")
    return pipe, dict(compiler_class=comp_cls.__name__, gate_class=gate_cls.__name__, advisor_enabled=False,
                      graph_file_sha256=fb.sha(graph_path))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build-data", action="store_true")
    mode.add_argument("--build-method-lock", dest="build", action="store_true")
    mode.add_argument("--preflight-all", "--preflight", dest="preflight", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--rescore", action="store_true")
    mode.add_argument("--worker-job", metavar="JOB_ID", help=argparse.SUPPRESS)
    p.add_argument("--run-commit", default=os.environ.get("FORMAL88_RUN_COMMIT"))
    p.add_argument("--out-dir", type=Path)
    p.add_argument("--limit", type=int, default=60)
    p.add_argument("--dest", type=Path)
    p.add_argument("--kit", type=Path, help="--build-data: the public97 kit directory (FORMAL88_KIT)")
    p.add_argument("--data", type=Path, help="--build-data: the public97 data root (FORMAL88_DATA_DIR)")
    a = p.parse_args()
    if a.build_data:
        print(json.dumps(build_data(a.kit, a.data, a.run_commit)))
        sys.exit(0)
    sys.exit(sess.entrypoint(sys.modules[__name__], expansion=False))
