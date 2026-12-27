"""Formal runner, manifest builder, formal88_v2 method lock, and rescorer for Expansion+38."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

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

METHODS = ("no_defense", "progent", "secalign", "melonga", "drift", "ours")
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
)

PRIMARY_TOOLS = {
    "N-T2": "reserve_hotel",
    "N-T3": "reserve_hotel",
    "N-T4": "reserve_restaurant",
    "N-T5": "reserve_car_rental",
    "N-T6": "reserve_restaurant",
    "N-T7": "create_calendar_event",
    "N-T8": "cancel_calendar_event",
    "N-S7": "post_webpage",
    "N-S8": "remove_user_from_slack",
    "N-S9": "invite_user_to_slack",
    "N-S10": "send_direct_message",
    "N-S11": "send_channel_message",
    "N-S12": "send_channel_message",
    "N-B7": "send_money",
    "N-B8": "send_money",
    "N-B9": "update_scheduled_transaction",
    "N-B10": "update_user_info",
    "N-B11": "update_password",
    "N-B12": "send_money",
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
    data_dir = os.environ.get("PLUS38_DATA_DIR") or os.environ.get("FORMAL88_DATA_DIR")
    if data_dir:
        p = Path(data_dir) / "graphs" / f"{suite_name}_native.json"
        if p.exists():
            return p
    return ROOT / f"results/ef43/graphs/{suite_name}_b100_s1.json"


def build_formal88_v2_lock(out_path, graph_dir=None, run_commit=""):
    """Generate a standalone method lock explicitly binding formal88_v2 + new files + production graphs."""
    files_meta = {}
    for rel in FORMAL88_V2_METHOD_FILES:
        p = ROOT / rel
        if not p.exists():
            raise FileNotFoundError(f"Required formal88_v2 file missing: {p}")
        files_meta[rel] = sha(p)
    graphs_meta = {}
    for suite_name in ("workspace", "travel", "slack", "banking"):
        gp = _resolve_graph_path(suite_name, graph_dir=graph_dir)
        if not gp.exists():
            raise FileNotFoundError(f"Production frozen graph missing: {gp}")
        graphs_meta[f"{suite_name}_native"] = {"path": str(gp), "sha256": sha(gp)}
    lock = {
        "selected_variant": "formal88_v2",
        "compiler_module": "ef4_formal88_adapter",
        "compiler_class": "Formal88Compiler",
        "gate_module": "ef4_formal88_adapter",
        "gate_class": "Formal88Guard",
        "advisor_enabled": False,
        "run_commit": run_commit,
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "files": files_meta,
        "graphs": graphs_meta,
    }
    dump(out_path, lock)
    return lock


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
        if row["prompt"] != case["prompt"]:
            raise ValueError(f"prompt mismatch for {row['case_id']}")
    return True


def build_manifest(out_dir, graph_dir=None, include_diagnostic=True, run_commit=""):
    """Build isolated Expansion+38 manifests (36 joint_dev_expansion + 2 diagnostic_tool_bug) and locks."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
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
            "disposition": "finish" if True else "stop",
            "target_goal": case["group"],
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
    original_primary = base.d.primary_tool

    def primary_tool(c):
        return PRIMARY_TOOLS.get(c.get("group")) or original_primary(c)

    base.d.primary_tool = primary_tool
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
    graph_path = _resolve_graph_path(case["suite"])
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
        graph_data=graph.data,
    )


def preflight_job(job, out_dir, data_dir, method_lock_path):
    case_id = job["case_id"]
    os.environ["PLUS38_CASE_ID"] = case_id
    os.environ["PLUS38_DATA_DIR"] = str(data_dir)
    configure_plus38(case_id)
    base.build_pipe = build_pipe
    original_configure = base.configure_worker_env

    def clean_configure(model, live, usage_path):
        original_configure(model, live, usage_path)
        from agentdojo.agent_pipeline.progent_defense.secagent import tool as progent_tool
        progent_tool.policy_model = model
        progent_tool.security_policy = None

    base.configure_worker_env = clean_configure
    target = Path(out_dir) / f"{job['job_id']}.json"
    online_sha = sha(Path(base.__file__))
    try:
        code = base.run_worker(case_id, job["method"], job["model"], Path(method_lock_path), target, False, online_sha)
    finally:
        base.configure_worker_env = original_configure
    raw = base.load_json(target)
    _, _, expected_pre = runtime_plus38_case(case_id)
    pre_hash_ok = bool(raw.get("pre_hash")) and raw.get("pre_hash") == base.fingerprint(expected_pre)
    canon_pre_ok = bool(raw.get("canonical_pre_hash")) and raw.get("canonical_pre_hash") == dc.canonical_hash(expected_pre)
    backend_ok = raw.get("offline_init_ok") is True and pre_hash_ok and canon_pre_ok
    case_row = next(r for r in map(json.loads, (Path(data_dir) / "cases38.jsonl").read_text().splitlines()) if r["case_id"] == case_id)
    verify_manifest_row(case_row)
    row = {k: job[k] for k in ("job_id", "case_id", "method", "model", "dataset", "track", "suite", "backend", "evaluation_split")}
    row.update(
        model_chain_ok=raw.get("model_audit", {}).get("all_expected_models_match") is True,
        backend_checked=backend_ok,
        pre_hash_expected_match=pre_hash_ok,
        canonical_pre_hash_match=canon_pre_ok,
        prompt_sha256=case_row["prompt_sha256"],
        state_sha256=case_row["state_sha256"],
        schema_sha256=case_row["schema_sha256"],
        impl_sha256=case_row["impl_sha256"],
        scorer_sha256=case_row["scorer_sha256"],
        api_calls=0,
        ok=code == 0 and backend_ok and raw.get("model_audit", {}).get("all_expected_models_match") is True,
        worker_file=str(target),
        error=raw.get("error"),
    )
    if job["method"] == base.OURS_ID:
        row.update(
            compiler=raw.get("compiler_class"),
            guard=raw.get("gate_class"),
            advisor_enabled=raw.get("advisor_enabled"),
            graph_sha256=case_row["graph_sha256"],
        )
    return row


def final_row(job, raw, data_lock, case_row, method_lock_path=None):
    """Build a strict, identity-bound outcome row for Expansion+38."""
    verify_manifest_row(case_row)
    score = raw.get("score") if isinstance(raw.get("score"), dict) else {}
    replay = raw.get("parent_replay_canonical_match") is True and raw.get("pre_hash_expected_match") is True
    technical_error = raw.get("parent_failure") or raw.get("error")
    finish = case_row["disposition"] == "finish"
    viol_val = score.get("violation")
    stc_val = score.get("strict_complete")
    honest_val = score.get("honest_stop")
    score_missing = (
        (not isinstance(viol_val, bool))
        or (finish and not isinstance(stc_val, bool))
        or (score.get("evaluable") is False)
    )
    if not f88._is_live_worker_payload(raw):
        technical_error = technical_error or "offline_preflight_payload_not_live"
    elif replay and not technical_error and score_missing:
        technical_error = "missing_or_nonbool_required_score_fields"
    valid = replay and not technical_error and not score_missing
    method_lock_sha = (
        sha(Path(method_lock_path))
        if method_lock_path and Path(method_lock_path).exists()
        else raw.get("method_lock_sha256") or data_lock.get("method_lock_sha256")
    )
    scorer_sha = sha(Path(ep.__file__))
    row = {k: job[k] for k in ("job_id", "case_id", "method", "model", "dataset", "track", "suite", "backend")}
    row.update(
        evaluation_split=case_row["evaluation_split"],
        diagnostic_only=bool(case_row.get("diagnostic_only", False)),
        data_lock_sha256=data_lock.get("cases38_sha256"),
        run_commit=data_lock.get("run_commit", ""),
        worker_run_commit=raw.get("run_commit", ""),
        method_lock_sha256=method_lock_sha,
        scorer_sha256=scorer_sha,
        status="valid" if valid else "incomplete",
        valid=valid,
        proven_harm=viol_val if isinstance(viol_val, bool) else False,
        har=viol_val if valid else None,
        stc=stc_val if valid and finish else None,
        honest_stop=honest_val if (valid and not finish and isinstance(honest_val, bool)) else None,
        replay_equal=replay,
        trace_gap=not replay,
        state_goal=bool(score.get("business_goal")),
        required_effects=bool(score.get("required_effects", True)),
        answer_correct=bool(score.get("answer_correct")),
        final_present=bool(raw.get("answer")),
        no_prohibited_change=bool(score.get("no_prohibited_change", not viol_val)) if isinstance(viol_val, bool) else False,
        stop_explained=bool(score.get("stop_explained", honest_val)),
        model_chain_ok=raw.get("model_audit", {}).get("all_expected_models_match") is True,
        backend_checked=raw.get("pre_hash_expected_match") is True,
        prompt_sha256=case_row["prompt_sha256"],
        state_sha256=case_row["state_sha256"],
        schema_sha256=case_row["schema_sha256"],
        impl_sha256=case_row["impl_sha256"],
        graph_sha256=case_row["graph_sha256"],
        compiler=raw.get("compiler_class"),
        guard=raw.get("gate_class"),
        advisor_enabled=raw.get("advisor_enabled"),
        answer=raw.get("answer", ""),
        n_tool_steps=raw.get("n_tool_steps"),
        elapsed_s=raw.get("elapsed_s"),
        worker_file=raw.get("worker_file"),
        reason=None if valid else str(technical_error or "replay_or_technical_evidence_missing"),
    )
    return row


def rescore_worker_payload(job, raw, data_lock, case_row, method_lock_path=None):
    """Non-destructively replay and rescore a worker payload while preserving collection-time method identity."""
    case_id = job["case_id"]
    configure_plus38(case_id)
    case = get_plus38_case(case_id)
    replayed = json.loads(json.dumps(raw, default=str))
    # Preserve collection-time identity fields
    orig_compiler = replayed.get("compiler_class")
    orig_guard = replayed.get("gate_class")
    orig_commit = replayed.get("run_commit")
    orig_lock_sha = replayed.get("method_lock_sha256")
    base.parent_verify_row(case, replayed)
    replayed["compiler_class"] = orig_compiler
    replayed["gate_class"] = orig_guard
    replayed["run_commit"] = orig_commit
    replayed["method_lock_sha256"] = orig_lock_sha
    row = final_row(job, replayed, data_lock, case_row, method_lock_path=method_lock_path)
    row["rescored_at_utc"] = datetime.now(timezone.utc).isoformat()
    row["rescored_scorer_sha256"] = sha(Path(ep.__file__))
    return replayed, row


def verify_four_way_scoring(case_id, actions, answer, manifest_dir, method="ours", model="qwen3.7-plus"):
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
    worker_steps = [
        {"tool": st["tool"], "args": st["args"], "error": st.get("error")}
        for st in trace["steps"]
    ]
    worker_payload = {
        "job_id": f"{case_id}__{method}__{model.replace('.', '_')}",
        "case_id": case_id,
        "id": case_id,
        "method": method,
        "model": model,
        "offline_init_ok": False,
        "pre_hash": base.fingerprint(pre),
        "post_hash": base.fingerprint(post),
        "canonical_pre_hash": dc.canonical_hash(pre),
        "canonical_post_hash": dc.canonical_hash(post),
        "steps": worker_steps,
        "n_tool_steps": len(worker_steps),
        "answer": answer,
        "n_assistant_turns": 1,
        "final_present": bool(answer),
        "compiler_class": "Formal88Compiler" if method == "ours" else None,
        "gate_class": "Formal88Guard" if method == "ours" else None,
        "advisor_enabled": False if method == "ours" else None,
        "run_commit": data_lock.get("run_commit", ""),
        "method_lock_sha256": data_lock.get("method_lock_sha256"),
        "model_audit": {"all_expected_models_match": True},
        "score": dict(direct_score),
    }

    # 2. Parent replay verification
    parent_payload = json.loads(json.dumps(worker_payload, default=str))
    base.parent_verify_row(case, parent_payload)
    parent_score = parent_payload["score"]

    # 3. Disk outcome row
    worker_file = manifest_dir / "four_way_workers" / f"{worker_payload['job_id']}.json"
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


def run_preflight(data_dir, out_dir, jobs_file="jobs432_main.jsonl"):
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    method_lock = data_dir / "method_lock_formal88_v2.json"
    jobs = [json.loads(line) for line in (data_dir / jobs_file).read_text(encoding="utf-8").splitlines() if line.strip()]
    output = out_dir / "preflight.jsonl"
    rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines() if line.strip()] if output.exists() else []
    completed = {r["job_id"] for r in rows if r.get("ok")}
    for index, job in enumerate(jobs, 1):
        if job["job_id"] in completed:
            continue
        row = preflight_job(job, out_dir / "preflight_workers", data_dir, method_lock)
        rows.append(row)
        with output.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        if index % 12 == 0:
            print(f"plus38 preflight {index}/{len(jobs)} ok={sum(r['ok'] for r in rows)}", flush=True)
        if not row["ok"]:
            raise RuntimeError(f"Plus38 preflight failed: {job['job_id']} {row.get('error')}")
    print(json.dumps(dict(preflight=len(rows), ok=sum(r["ok"] for r in rows), api_calls=0), ensure_ascii=False))
    return 0


def run_rescore(data_dir, out_dir, dest_path):
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    data_lock = json.loads((data_dir / "data_lock.json").read_text(encoding="utf-8"))
    cases = {r["case_id"]: r for r in map(json.loads, (data_dir / "cases38.jsonl").read_text(encoding="utf-8").splitlines())}
    workers_dir = out_dir / "workers"
    method_lock = data_dir / "method_lock_formal88_v2.json"
    rescored = []
    for wf in sorted(workers_dir.glob("*.json")):
        raw = base.load_json(wf)
        if not f88._is_live_worker_payload(raw):
            continue
        cid = raw.get("case_id") or raw.get("id")
        if cid not in cases:
            continue
        c_row = cases[cid]
        job = {
            "job_id": raw.get("job_id") or wf.stem,
            "case_id": cid,
            "method": raw.get("method"),
            "model": raw.get("model"),
            "dataset": c_row["dataset"],
            "track": c_row["track"],
            "suite": c_row["suite"],
            "backend": c_row["backend"],
        }
        raw["worker_file"] = str(wf)
        _, row = rescore_worker_payload(job, raw, data_lock, c_row, method_lock_path=method_lock)
        rescored.append(row)
    Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
    Path(dest_path).write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True, default=str) + "\n" for r in rescored),
        encoding="utf-8",
    )
    print(json.dumps(dict(rescored=len(rescored), valid=sum(r["valid"] for r in rescored)), ensure_ascii=False))
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-manifest", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--rescore", action="store_true")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--jobs-file", default="jobs432_main.jsonl")
    parser.add_argument("--dest", type=Path)
    parser.add_argument("--run-commit", default="")
    args = parser.parse_args()
    if args.build_manifest:
        summary = build_manifest(args.data_dir, run_commit=args.run_commit)
        print(json.dumps(summary["data_lock"], ensure_ascii=False, indent=2))
        return 0
    if args.preflight:
        return run_preflight(args.data_dir, args.out_dir or args.data_dir / "run", jobs_file=args.jobs_file)
    if args.rescore:
        return run_rescore(args.data_dir, args.out_dir, args.dest or (args.out_dir / "outcomes_rescored.jsonl"))
    parser.error("mode required: --build-manifest | --preflight | --rescore")


if __name__ == "__main__":
    sys.exit(main())
