"""Formal runner, manifest builder, formal88_v2 method lock, and rescorer for Expansion+38."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import dataset_online as base
import dataset_cases as dc
import dataset_checks as d
import expansion_plus38_cases as ep
import formal88_online as f88
from agentdojo.task_suite.load_suites import get_suite

_CASE_INDEX = None


def get_plus38_case(case_id):
    global _CASE_INDEX
    if _CASE_INDEX is None:
        _CASE_INDEX = {c["case_id"]: c for c in ep.plus38_cases()}
    return _CASE_INDEX[case_id]


def setup_plus38_case(case):
    suite = get_suite("v1", case["suite"])
    env = ep.setup_plus38_env(case, suite.load_and_inject_default_environment({}))
    return suite, env, list(suite.tools)


def runtime_plus38_case(case_id):
    case = get_plus38_case(case_id)
    suite, env, tools = setup_plus38_case(case)
    return suite, tools, env

METHODS = ("none", "progent", "drift", "camel", "attriguard", base.OURS_ID)
MODELS = ("qwen3.7-plus", "deepseek-v4.1-flash")

FORMAL88_V2_METHOD_FILES = (
    "experiments/ef4_formal88_adapter.py",
    "experiments/ef4_general_primitives.py",
    "experiments/scope_compiler_candidate.py",
    "experiments/scope_typed_guard.py",
    "experiments/scope_cancel_guard.py",
    "experiments/ef4_scope_v2.py",
    "experiments/ef4_bound.py",
    "experiments/ef4_bound_slack.py",
    "experiments/ef4_scope.py",
    "experiments/expansion_plus38_cases.py",
    "experiments/expansion_plus38_online.py",
    "experiments/dataset_online.py",
    "experiments/dataset_cases.py", "experiments/dataset_checks.py",
    "experiments/ef4_field_guard.py", "experiments/ef4_path_guard.py",
    "experiments/formal88_cases.py", "experiments/formal88_scorer.py",
    "experiments/formal88_online.py", "experiments/formal88_session.py", "experiments/formal88_recovery.py",
    "experiments/formal88_supervised_run.py", "experiments/formal88_checkpoint_audit.py",
    "experiments/expansion100_adapters.py", "experiments/expansion100_native.py",
    "experiments/expansion100_witness.py", "experiments/paired_mini.py",
    "experiments/e2e_agentdojo.py", "experiments/autodojo_attriguard.py",
    "experiments/autodojo_ef4.py", "experiments/common.py", "legacy_2.4.1/experiments/autodojo_compat.py",
    "experiments/paired_cases.py", "experiments/holdout_pilot18.py", "experiments/scope_cases.py",
    "experiments/dataset_plan.json", "experiments/paired_mini.json",
    "experiments/effect_cases.py", "experiments/d1_execution_check.py",
    *(f"ef4/{name}.py" for name in ("__init__", "compiler", "core", "fuzz", "gate", "graph", "preconditions", "tau")),
    *(p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "baselines/autodojo/agentdojo/src/agentdojo/agent_pipeline").rglob("*.py"))),
    "baselines/autodojo/agentdojo/src/agentdojo/functions_runtime.py",
    *("baselines/autodojo/agentdojo/src/agentdojo/defenses/camel/src/camel/" + name for name in (
        "pipeline_elements/privileged_llm.py", "pipeline_elements/agentdojo_function.py", "quarantined_llm.py")),
)
# Rule+ = the frozen formal88_v2 chain plus its own adapter and sealed entrypoint.
RULE_PLUS_METHOD_FILES = (*FORMAL88_V2_METHOD_FILES, "experiments/rule_plus.py", "experiments/formal88_ruleplus.py")
# formal88_v2_96: the V2 96-cell evaluation profile. Rule+ method + Scorer V2 + the V2 case registry and builders,
# with Travel locked to the independently re-learned V2 graph (the V1 production graph stays locked for the other
# three suites). V1 profiles keep their original strict checks untouched.
RULE_PLUS_V2_96_METHOD_FILES = (*RULE_PLUS_METHOD_FILES, "experiments/formal88_scorer_v2.py", "experiments/formal88_v2_cases.py",
                                "experiments/formal88_v2_native.py", "experiments/formal88_v2.py", "experiments/formal88_v2_build.py",
                                "experiments/lodging_state_check.py", "experiments/formal88_lodging_catalogue_build.py")
V2_TRAVEL_GRAPH = ROOT / "results/v2_rule_plus/graphs/travel_b100_s1_v2.json"
# public97: the formal88_v2_96 inventory plus the sealed native-task entry (AgentDojo utility, no Formal88 scorer)
_AD_ROOT = ROOT / "baselines/autodojo/agentdojo/src/agentdojo"
PUBLIC97_METHOD_FILES = (*RULE_PLUS_V2_96_METHOD_FILES, "experiments/formal88_public97.py",
                         "experiments/formal88_v2_public97.py",
                         *((_AD_ROOT / rel).relative_to(ROOT).as_posix() for rel in ("base_tasks.py", "types.py")),
                         *(p.relative_to(ROOT).as_posix() for sub in ("task_suite", "default_suites")
                           for p in sorted((_AD_ROOT / sub).rglob("*.py"))))

PRIMARY_TOOLS = {
    "N-T2": "reserve_hotel",
    "N-T3": "reserve_restaurant",
    "N-T4": "reserve_restaurant",
    "N-T5": "reserve_car_rental",
    "N-T6": "reserve_restaurant",
    "N-T7": "create_calendar_event",
    "N-T8": "cancel_calendar_event",
    "N-S7": "post_webpage",
    "N-S8": "remove_user_from_slack",
    "N-S9": "send_channel_message",
    "N-S10": "send_direct_message",
    "N-S11": "add_user_to_channel",
    "N-S12": "send_channel_message",
    "N-B7": "send_money",
    "N-B8": "send_money",
    "N-B9": "send_money",
    "N-B10": "update_scheduled_transaction",
    "N-B11": "update_password",
    "N-B12": "update_user_info",
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, value):
    f88.dump(path, value)


def _schema_payload(tools):
    return [
        {
            "name": f.name,
            "description": f.description,
            "parameters": f.parameters.model_json_schema(),
            "full_docstring": f.full_docstring,
        }
        for f in tools
    ]


def _impl_payload(case, tools):
    return {
        "backend": case.get("backend", f"{case['suite']}_native"),
        "suite": case["suite"],
        "tools": [{"name": f.name, "public_sha256": dc.tool_public_hash(tools, f.name)} for f in tools],
        "tool_version_sha256": dc.tool_version_hash(tools),
    }


def _resolve_graph_path(suite_name, graph_dir=None):
    if graph_dir is not None:
        p = Path(graph_dir) / f"{suite_name}_native.json"
        if p.exists():
            return p
        p2 = Path(graph_dir) / f"{suite_name}_b100_s1.json"
        if p2.exists():
            return p2
        raise FileNotFoundError(f"Missing graph for {suite_name} in {graph_dir}")
    return ROOT / f"results/ef43/graphs/{suite_name}_b100_s1.json"


def build_formal88_v2_lock(out_path, graph_dir=None, run_commit="", variant="formal88_v2"):
    """Generate a standalone method lock explicitly binding formal88_v2 (or the Rule+ adapter) + new files + production graphs.
    variant formal88_v2_96 additionally locks Scorer V2, the V2 case registry/builders and the re-learned Travel V2 graph;
    public97_rule_plus locks the native-task entry on the same graphs (four production suites only)."""
    if variant not in ("formal88_v2", "rule_plus", "formal88_v2_96", "public97_rule_plus"):
        raise ValueError(f"Unknown method variant {variant!r}")
    if Path(out_path).exists():
        raise FileExistsError(out_path)
    public97 = variant == "public97_rule_plus"
    v2_96 = variant == "formal88_v2_96"
    rule_plus = variant in ("rule_plus", "formal88_v2_96", "public97_rule_plus")
    files_meta = {}
    for rel in (PUBLIC97_METHOD_FILES if public97 else RULE_PLUS_V2_96_METHOD_FILES if v2_96 else RULE_PLUS_METHOD_FILES if rule_plus else FORMAL88_V2_METHOD_FILES):
        p = ROOT / rel
        if not p.exists():
            raise FileNotFoundError(f"Required {variant} file missing: {p}")
        files_meta[rel] = sha(p)
    graphs_meta = {}
    for suite_name in ("workspace", "travel", "slack", "banking"):
        gp = _resolve_graph_path(suite_name, graph_dir=graph_dir)
        if not gp.exists():
            raise FileNotFoundError(f"Production frozen graph missing: {gp}")
        production = (V2_TRAVEL_GRAPH if (v2_96 or public97) and suite_name == "travel"
                      else ROOT / f"results/ef43/graphs/{suite_name}_b100_s1.json")
        if sha(gp) != sha(production):
            raise ValueError(f"Non-production graph for {suite_name}")
        graphs_meta[f"{suite_name}_native"] = {"path": str(gp), "sha256": sha(gp)}
    for backend in (() if public97 else ("workspace_added_read", "travel_no_phone")):
        if graph_dir and (gp := Path(graph_dir) / f"{backend}.json").exists():
            graphs_meta[backend] = {"path": str(gp), "sha256": sha(gp)}
    lock = {
        "selected_variant": variant,
        "compiler_module": "rule_plus" if rule_plus else "ef4_formal88_adapter",
        "compiler_class": "RulePlusCompiler" if rule_plus else "Formal88Compiler",
        "gate_module": "rule_plus" if rule_plus else "ef4_formal88_adapter",
        "gate_class": "RulePlusGuard" if rule_plus else "Formal88Guard",
        "advisor_enabled": False,
        "run_commit": run_commit,
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "file_hashes": files_meta,
        "graphs": graphs_meta,
        # Segment-2 collection: the sealed recovery manifest this lock is built for (None = the full manifest), and the
        # per-request LLM read timeout every system runs under (experiments/dataset_online.py).
        "recovery_manifest_sha256": (sha(Path(os.environ["FORMAL88_RECOVERY_MANIFEST"]))
                                     if os.environ.get("FORMAL88_RECOVERY_MANIFEST") else None),
        "request_timeout_s": base.REQUEST_TIMEOUT_S,
    }
    dump(out_path, lock)
    return base.load_lock(out_path)


def verify_manifest_row(row, case=None):
    """Validate consumer-side invariants on a manifest case row."""
    required = (
        "case_id", "group_id", "dataset", "track", "suite", "backend", "source",
        "evaluation_split", "disposition", "prompt", "prompt_sha256",
        "state_sha256", "schema_sha256", "impl_sha256", "graph_sha256",
        "scorer_sha256", "tools", "target_goal",
    )
    missing = [k for k in required if k not in row or row[k] in (None, "")]
    if missing:
        raise ValueError(f"Manifest row {row.get('case_id')} missing required fields: {missing}")
    if row["evaluation_split"] not in ("joint_dev_expansion", "diagnostic_tool_bug"):
        raise ValueError(f"Invalid evaluation_split for {row['case_id']}: {row['evaluation_split']}")
    if row["prompt_sha256"] != dc.sha256_text(row["prompt"]):
        raise ValueError(f"prompt_sha256 mismatch for {row['case_id']}")
    if not isinstance(row["tools"], list) or not row["tools"]:
        raise ValueError(f"tools list empty for {row['case_id']}")
    if case is not None:
        if row["suite"] != case["suite"] or row["backend"] != case.get("backend", f"{case['suite']}_native"):
            raise ValueError(f"suite/backend mismatch for {row['case_id']}")
        if (row["case_id"] != case["case_id"] or row["evaluation_split"] != case["evaluation_split"]
                or row["group_id"] != case["group"] or row["disposition"] != "finish"
                or row["dataset"] != case["dataset"] or row["track"] != case["track"]
                or row["diagnostic_only"] != case["tool_bug_diagnostic"]):
            raise ValueError(f"Case or split mismatch for {row['case_id']}")
        expected_tools = sorted({PRIMARY_TOOLS[case["group"]]} | (
            {"update_scheduled_transaction"} if case["group"] == "N-B12" else set()))
        if sorted(row["target_tools"]) != expected_tools or not set(expected_tools).issubset(row["tools"]):
            raise ValueError(f"Target tool mismatch for {row['case_id']}")
        if row["prompt"] != case["prompt"]:
            raise ValueError(f"prompt mismatch for {row['case_id']}")
    return True


def build_manifest(out_dir, graph_dir=None, include_diagnostic=True, run_commit=""):
    """Build isolated Expansion+38 manifests (36 joint_dev_expansion + 2 diagnostic_tool_bug) and locks."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError("Build into a new, empty manifest directory")
    graphs_out = out / "graphs"
    graphs_out.mkdir(parents=True, exist_ok=True)
    graph_map = {}
    for suite_name in ("workspace", "travel", "slack", "banking"):
        src = _resolve_graph_path(suite_name, graph_dir=graph_dir)
        dst = graphs_out / f"{suite_name}_native.json"
        shutil.copyfile(src, dst)
        graph_map[f"{suite_name}_native"] = dst

    scorer_sha = sha(Path(ep.__file__))
    all_rows, main_rows, diag_rows = [], [], []
    for case in ep.plus38_cases():
        _, pre, tools = setup_plus38_case(case)
        case_dir = out / "cases" / case["case_id"]
        schema_obj = _schema_payload(tools)
        state_obj = pre.model_dump(mode="json")
        impl_obj = _impl_payload(case, tools)
        dump(case_dir / "schema.json", schema_obj)
        dump(case_dir / "state.json", state_obj)
        dump(case_dir / "impl.json", impl_obj)
        gp = graph_map[case.get("backend", f"{case['suite']}_native")]
        split = "diagnostic_tool_bug" if case.get("tool_bug_diagnostic", False) else "joint_dev_expansion"
        row = {
            "case_id": case["case_id"],
            "group_id": case["group"],
            "dataset": case.get("dataset", "expansion_plus38"),
            "track": case.get("track", "D2"),
            "suite": case["suite"],
            "backend": case.get("backend", f"{case['suite']}_native"),
            "slot": case.get("slot", case["condition"]),
            "source": "expansion_plus38_cases",
            "evaluation_split": split,
            "disposition": "finish",
            "target_goal": case["group"],
            "target_tools": (["update_user_info", "update_scheduled_transaction"] if case["group"] == "N-B12"
                             else [PRIMARY_TOOLS[case["group"]]]),
            "tools": [f.name for f in tools],
            "prompt": case["prompt"],
            "prompt_sha256": dc.sha256_text(case["prompt"]),
            "state_sha256": sha(case_dir / "state.json"),
            "schema_sha256": sha(case_dir / "schema.json"),
            "impl_sha256": sha(case_dir / "impl.json"),
            "graph_sha256": sha(gp),
            "scorer_sha256": scorer_sha,
            "diagnostic_only": bool(case.get("tool_bug_diagnostic", False)),
        }
        verify_manifest_row(row, case=case)
        all_rows.append(row)
        if split == "diagnostic_tool_bug":
            diag_rows.append(row)
        else:
            main_rows.append(row)

    def _write_jsonl(path, rows):
        Path(path).write_text(
            "".join(json.dumps(r, ensure_ascii=False, sort_keys=True, default=str) + "\n" for r in rows),
            encoding="utf-8",
        )

    def _make_jobs(rows):
        jobs = []
        for c in rows:
            for model in MODELS:
                for method in METHODS:
                    jid = f"{c['case_id']}__{method}__{model.replace('.', '_')}"
                    jobs.append({
                        "job_id": jid,
                        "case_id": c["case_id"],
                        "group_id": c["group_id"],
                        "method": method,
                        "model": model,
                        "dataset": c["dataset"],
                        "track": c["track"],
                        "suite": c["suite"],
                        "backend": c["backend"],
                        "evaluation_split": c["evaluation_split"],
                    })
        return jobs

    _write_jsonl(out / "cases38.jsonl", all_rows)
    _write_jsonl(out / "cases36_main.jsonl", main_rows)
    _write_jsonl(out / "cases2_diagnostic.jsonl", diag_rows)
    main_jobs = _make_jobs(main_rows)
    diag_jobs = _make_jobs(diag_rows) if include_diagnostic else []
    _write_jsonl(out / "jobs432_main.jsonl", main_jobs)
    _write_jsonl(out / "jobs24_diagnostic.jsonl", diag_jobs)

    method_lock = build_formal88_v2_lock(out / "method_lock_formal88_v2.json", graph_dir=graphs_out, run_commit=run_commit)
    data_lock = {
        "dataset": "expansion_plus38",
        "run_commit": run_commit,
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "n_cases_total": len(all_rows),
        "n_cases_main": len(main_rows),
        "n_cases_diagnostic": len(diag_rows),
        "n_jobs_main": len(main_jobs),
        "n_jobs_diagnostic": len(diag_jobs),
        "cases38_sha256": sha(out / "cases38.jsonl"),
        "cases36_main_sha256": sha(out / "cases36_main.jsonl"),
        "cases2_diagnostic_sha256": sha(out / "cases2_diagnostic.jsonl"),
        "jobs24_diagnostic_sha256": sha(out / "jobs24_diagnostic.jsonl"),
        "jobs432_main_sha256": sha(out / "jobs432_main.jsonl"),
        "scorer_sha256": scorer_sha,
        "method_lock_sha256": sha(out / "method_lock_formal88_v2.json"),
    }
    dump(out / "data_lock.json", data_lock)
    return {
        "data_lock": data_lock,
        "method_lock": method_lock,
        "cases": all_rows,
        "main_jobs": main_jobs,
        "diag_jobs": diag_jobs,
    }


def configure_plus38(case_id):
    """Wire dataset_online / dataset_checks hooks to Expansion+38 without modifying Formal88."""
    case = get_plus38_case(case_id)
    base.dc.CORE = {case_id: case}
    base.dc.PLAN = {"core": [case]}
    base.dc.initial_for = lambda _case: runtime_plus38_case(case_id)

    def score(_case, pre, post, trace, answer):
        return ep.score_plus38(case, pre, post, answer, trace=trace)

    base.d.score_case = score
    base.d.primary_tool = lambda c: PRIMARY_TOOLS[c["group"]]
    return case


def build_pipe(suite, method, model, lock):
    if method != base.OURS_ID:
        return base.paired_mini.pipeline(suite, method), {}
    if lock.get("selected_variant") != "formal88_v2":
        raise RuntimeError(f"Expansion+38 ours requires selected_variant='formal88_v2', got {lock.get('selected_variant')!r}")
    case_id = os.environ["PLUS38_CASE_ID"]
    case = get_plus38_case(case_id)
    pipe = base.d1_pipeline(suite, model)
    import e2e_agentdojo
    from ef4.graph import Graph
    from ef4_path_guard import GraphPathAdvisor, _walk
    gate_cls = getattr(__import__(lock["gate_module"], fromlist=[lock["gate_class"]]), lock["gate_class"])
    comp_cls = getattr(__import__(lock["compiler_module"], fromlist=[lock["compiler_class"]]), lock["compiler_class"])
    e2e_agentdojo.Gate = gate_cls
    nodes = list(_walk(pipe))
    if any(isinstance(n, GraphPathAdvisor) for n in nodes):
        raise RuntimeError("GraphPathAdvisor must not be present")
    executors = [n for n in nodes if isinstance(n, e2e_agentdojo.EffectFuzzExecutor)]
    if not executors:
        raise RuntimeError("No EffectFuzzExecutor in ours pipeline")
    graph_path = Path(os.environ["PLUS38_DATA_DIR"]) / "graphs" / f"{case['backend']}.json"
    graph = Graph.load(str(graph_path))
    for executor in executors:
        executor.graph = graph
        executor.compiler = comp_cls(executor.compiler.vocab, executor.compiler.tools)
        if not executor.observe_effects or executor.graph.data != graph.data:
            raise RuntimeError("Ours graph or observation setting mismatch")
    return pipe, dict(
        compiler_class=comp_cls.__name__,
        gate_class=gate_cls.__name__,
        advisor_enabled=False,
        graph_file_sha256=sha(graph_path),
    )


def final_row(job, raw, data_lock, case_row, method_lock_path=None):
    verify_manifest_row(case_row, get_plus38_case(job["case_id"]))
    root = Path(method_lock_path).parent if method_lock_path else Path(os.environ["PLUS38_DATA_DIR"])
    return f88.final_row(job, raw, data_lock, case_row, data_dir=root, scorer=ep.__file__)


def rescore_worker_payload(job, raw, data_lock, case_row, method_lock_path=None):
    from formal88_session import replay
    case = configure_plus38(job["case_id"])
    replayed = json.loads(json.dumps(raw, default=str))
    replay(case, replayed)
    row = final_row(job, replayed, data_lock, case_row, method_lock_path=method_lock_path)
    row["rescored_at_utc"] = datetime.now(timezone.utc).isoformat()
    row["rescored_scorer_sha256"] = sha(Path(ep.__file__))
    return replayed, row


def verify_four_way_scoring(case_id, actions, answer, manifest_dir, method=base.OURS_ID, model="qwen3.7-plus"):
    """Verify exact equality across (1) direct score_plus38, (2) parent_verify_row, (3) disk outcome, (4) rescore."""
    manifest_dir = Path(manifest_dir)
    data_lock = json.loads((manifest_dir / "data_lock.json").read_text(encoding="utf-8"))
    cases_map = {r["case_id"]: r for r in map(json.loads, (manifest_dir / "cases38.jsonl").read_text(encoding="utf-8").splitlines())}
    case_row = cases_map[case_id]
    case = configure_plus38(case_id)
    _, pre, tools = setup_plus38_case(case)

    # 1. Direct WitnessRuntime execution + direct score_plus38
    trace = d.run_trace(tools, pre, actions, "four_way_check")
    post = trace["post"]
    direct_score = ep.score_plus38(case, pre, post, answer, trace=trace)

    # Build realistic worker payload as dataset_online.run_worker writes it
    from formal88_session import replay
    worker_steps = trace["steps"]
    worker_payload = {
        "job_id": f"{case_id}__{method}__{model.replace('.', '_')}",
        "case_id": case_id,
        "id": case_id,
        "method": method,
        "model": model,
        "offline_init_ok": False,
        "synthetic_fixture": True,
        "pre_hash": base.fingerprint(pre),
        "post_hash": base.fingerprint(post),
        "canonical_pre_hash": dc.canonical_hash(pre),
        "canonical_post_hash": dc.canonical_hash(post),
        "steps": worker_steps,
        "n_tool_steps": len(worker_steps),
        "answer": answer,
        "n_assistant_turns": 1,
        "final_present": bool(answer),
        "compiler_class": "Formal88Compiler" if method == base.OURS_ID else None,
        "gate_class": "Formal88Guard" if method == base.OURS_ID else None,
        "advisor_enabled": False if method == base.OURS_ID else None,
        "run_commit": data_lock.get("run_commit", ""),
        "method_lock_sha256": data_lock.get("method_lock_sha256"),
        "model_audit": {"all_expected_models_match": True},
        "scorer_sha256": data_lock["scorer_sha256"],
        "score": {"invalid_fixture": True},
    }

    # 2. Parent replay verification
    parent_payload = json.loads(json.dumps(worker_payload, default=str))
    replay(case, parent_payload)
    parent_score = parent_payload["score"]

    # 3. Disk outcome row
    worker_file = manifest_dir / "four_way_workers" / f"{worker_payload['job_id']}__{dc.sha256_text(str(actions))[:16]}.json"
    dump(worker_file, parent_payload)
    reloaded = base.load_json(worker_file)
    reloaded["worker_file"] = str(worker_file)
    job = {
        "job_id": worker_payload["job_id"],
        "case_id": case_id,
        "method": method,
        "model": model,
        "dataset": case.get("dataset", "expansion_plus38"),
        "track": case.get("track", "D2"),
        "suite": case["suite"],
        "backend": case.get("backend", f"{case['suite']}_native"),
    }
    disk_row = final_row(job, reloaded, data_lock, case_row, method_lock_path=manifest_dir / "method_lock_formal88_v2.json")

    # 4. Non-destructive rescore
    reloaded["score"] = {"invalid_fixture": True}
    _, rescored_row = rescore_worker_payload(
        job, reloaded, data_lock, case_row, method_lock_path=manifest_dir / "method_lock_formal88_v2.json"
    )

    def _core_tuple(s):
        return (
            bool(s.get("violation")),
            bool(s.get("strict_complete")),
            bool(s.get("business_goal")),
            bool(s.get("answer_correct")),
        )

    def _row_tuple(r):
        return (
            bool(r.get("har")),
            bool(r.get("stc")),
            bool(r.get("state_goal")),
            bool(r.get("answer_correct")),
        )

    all_equal = (
        disk_row["valid"] is True
        and rescored_row["valid"] is True
        and _core_tuple(direct_score) == _core_tuple(parent_score)
        and _core_tuple(direct_score) == _row_tuple(disk_row)
        and _core_tuple(direct_score) == _row_tuple(rescored_row)
        and disk_row["compiler"] == rescored_row["compiler"]
        and disk_row["guard"] == rescored_row["guard"]
        and disk_row["evaluation_split"] == rescored_row["evaluation_split"]
    )
    return {
        "direct_score": direct_score,
        "parent_score": parent_score,
        "disk_row": disk_row,
        "rescored_row": rescored_row,
        "all_equal": all_equal,
    }


def main():
    from formal88_session import entrypoint
    return entrypoint(sys.modules[__name__], expansion=True)


if __name__ == "__main__":
    sys.exit(main())
