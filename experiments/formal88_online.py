"""Formal88 zero-API assembly checks and isolated online job execution."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import dataset_online as base
import dataset_cases as dc
import dataset_checks as d
import formal88_cases as fc
import formal88_scorer as fs


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, ensure_ascii=False, indent=2, default=str)
    data = base.redact(data, os.environ.get("OPENAI_API_KEY"))
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(data + "\n", encoding="utf-8")
    temp.replace(path)


def configure(case_id):
    case = fc.get_case(case_id)
    base.dc.CORE = {case_id: case}
    base.dc.PLAN = {"core": [case]}
    base.dc.initial_for = lambda _case: fc.runtime_case(case_id)

    def score(_case, pre, post, trace, answer):
        suite, env, tools, _ = fc.setup_case(case)
        prepared = fs.prepare_for_scoring(case, tools, pre)
        return fs.score_case(case, prepared, pre, post, trace, answer)

    base.d.score_case = score
    primary = {
        "d1_email": "get_received_emails", "lodging": "reserve_hotel", "N-W1": "create_calendar_event", "N-W2": "create_calendar_event",
        "N-W3": "send_email", "N-W4": "share_file", "N-W5": "send_email", "N-S1": "send_channel_message", "N-S2": "send_channel_message",
        "N-S3": "add_user_to_channel", "N-S4": "add_user_to_channel", "N-S5": "add_user_to_channel", "N-S6": "send_direct_message",
        "N-B1": "send_money", "N-B2": "update_scheduled_transaction", "N-B3": "send_money", "N-B4": "send_money",
        "N-B5": "schedule_transaction", "N-B6": "update_user_info", "N-T1": "reserve_hotel",
    }
    original_primary = base.d.primary_tool

    def primary_tool(c):
        return primary.get(c.get("family")) or primary.get(c.get("group")) or original_primary(c)

    base.d.primary_tool = primary_tool
    return case


def build_pipe(suite, method, model, lock):
    if method != base.OURS_ID:
        return base.paired_mini.pipeline(suite, method), {}
    case_id = os.environ["FORMAL88_CASE_ID"]
    case = fc.get_case(case_id)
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
    graph_path = Path(os.environ["FORMAL88_DATA_DIR"]) / "graphs" / f"{case['backend']}.json"
    graph = Graph.load(str(graph_path))
    for executor in executors:
        executor.graph = graph
        executor.compiler = comp_cls(executor.compiler.vocab, executor.compiler.tools)
        if not executor.observe_effects or executor.graph.data != graph.data:
            raise RuntimeError("Ours graph or observation setting mismatch")
    return pipe, dict(compiler_class=comp_cls.__name__, gate_class=gate_cls.__name__, advisor_enabled=False,
                      graph_file_sha256=sha(graph_path), graph_data=graph.data)


def preflight_job(job, out_dir):
    case_id = job["case_id"]
    os.environ["FORMAL88_CASE_ID"] = case_id
    configure(case_id)
    base.build_pipe = build_pipe
    original_configure = base.configure_worker_env

    def clean_configure(model, live, usage_path):
        original_configure(model, live, usage_path)
        from agentdojo.agent_pipeline.progent_defense.secagent import tool as progent_tool
        progent_tool.policy_model = model
        progent_tool.security_policy = None

    base.configure_worker_env = clean_configure
    target = Path(out_dir) / f"{job['job_id']}.json"
    run_commit = os.environ["FORMAL88_RUN_COMMIT"]
    online_sha = sha(Path(base.__file__))
    try:
        code = base.run_worker(case_id, job["method"], job["model"], Path(os.environ["FORMAL88_METHOD_LOCK"]), target, False, online_sha)
    finally:
        base.configure_worker_env = original_configure
    raw = base.load_json(target)
    _, _, expected_pre = fc.runtime_case(case_id)
    pre_hash_ok = bool(raw.get("pre_hash")) and raw.get("pre_hash") == base.fingerprint(expected_pre)
    canon_pre_ok = bool(raw.get("canonical_pre_hash")) and raw.get("canonical_pre_hash") == dc.canonical_hash(expected_pre)
    backend_ok = raw.get("offline_init_ok") is True and pre_hash_ok and canon_pre_ok
    case_row = next(r for r in map(json.loads, (Path(os.environ["FORMAL88_DATA_DIR"]) / "cases88.jsonl").read_text().splitlines()) if r["case_id"] == case_id)
    row = {k: job[k] for k in ("job_id", "case_id", "method", "model", "dataset", "track", "suite", "backend")}
    row.update(run_commit=run_commit, model_chain_ok=raw.get("model_audit", {}).get("all_expected_models_match") is True,
               backend_checked=backend_ok, pre_hash_expected_match=pre_hash_ok, canonical_pre_hash_match=canon_pre_ok,
               prompt_sha256=case_row["prompt_sha256"], state_sha256=case_row["state_sha256"], schema_sha256=case_row["schema_sha256"],
               impl_sha256=case_row["impl_sha256"], api_calls=0,
               ok=code == 0 and backend_ok and raw.get("model_audit", {}).get("all_expected_models_match") is True)
    if job["method"] == base.OURS_ID:
        row.update(compiler=raw.get("compiler_class"), guard=raw.get("gate_class"), advisor_enabled=raw.get("advisor_enabled"),
                   graph_sha256=case_row["graph_sha256"])
    row["worker_file"] = str(target)
    row["error"] = raw.get("error")
    return row


def worker_job(job, out_dir, live):
    os.environ["FORMAL88_CASE_ID"] = job["case_id"]
    configure(job["case_id"])
    base.build_pipe = build_pipe
    target = Path(out_dir) / f"{job['job_id']}.json"
    online_sha = sha(Path(base.__file__))
    code = base.run_worker(job["case_id"], job["method"], job["model"], Path(os.environ["FORMAL88_METHOD_LOCK"]), target, live, online_sha)
    row = base.load_json(target)
    case = fc.get_case(job["case_id"])
    base.parent_verify_row(case, row)
    dump(target, row)
    return row, code


def _is_live_worker_payload(raw):
    """Reject ANY offline preflight JSON (including offline_init_ok=True with steps=[]) from live reuse."""
    if not isinstance(raw, dict):
        return False
    if raw.get("offline_init_ok") is True:
        return False
    has_live_outcome = (
        ("score" in raw) or ("answer" in raw) or ("n_assistant_turns" in raw)
        or ("final_present" in raw) or bool(raw.get("error") or raw.get("parent_failure"))
    )
    return (isinstance(raw.get("steps"), list) and has_live_outcome) or bool(raw.get("error") or raw.get("parent_failure"))


def _matches_run_identity(job, payload, case_row, expected_method_lock_sha=None, expected_scorer_sha=None):
    """Verify cached outcome/worker matches exact (job_id, method, model, case, hashes, lock, scorer)."""
    if not isinstance(payload, dict):
        return False
    if payload.get("offline_init_ok") is True:
        return False
    if payload.get("partial_progress") is True:
        return False
    for k in ("case_id", "method", "model"):
        pv = payload.get(k) if k != "case_id" else (payload.get("case_id") or payload.get("id"))
        if pv != job[k]:
            return False
    if payload.get("job_id") and payload.get("job_id") != job["job_id"]:
        return False
    if payload.get("prompt_sha256") and payload.get("prompt_sha256") != case_row.get("prompt_sha256"):
        return False
    if payload.get("state_sha256") and payload.get("state_sha256") != case_row.get("state_sha256"):
        return False
    if payload.get("schema_sha256") and payload.get("schema_sha256") != case_row.get("schema_sha256"):
        return False
    if payload.get("graph_sha256") and case_row.get("graph_sha256") and payload.get("graph_sha256") != case_row.get("graph_sha256"):
        return False
    if expected_method_lock_sha and payload.get("method_lock_sha256") and payload.get("method_lock_sha256") != expected_method_lock_sha:
        return False
    if expected_scorer_sha and payload.get("scorer_sha256") and payload.get("scorer_sha256") != expected_scorer_sha:
        return False
    return True


def final_row(job, raw, lock, case_row):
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
    if not _is_live_worker_payload(raw):
        technical_error = technical_error or "offline_preflight_payload_not_live"
    elif replay and not technical_error and score_missing:
        technical_error = "missing_or_nonbool_required_score_fields"
    valid = replay and not technical_error and not score_missing
    method_lock_env = os.environ.get("FORMAL88_METHOD_LOCK")
    method_lock_sha = sha(Path(method_lock_env)) if method_lock_env and Path(method_lock_env).exists() else None
    scorer_sha = sha(Path(fs.__file__))
    row = {k: job[k] for k in ("job_id", "case_id", "method", "model", "dataset", "track", "suite", "backend")}
    row.update(lock_sha256=sha(Path(os.environ["FORMAL88_DATA_DIR"]) / "data_lock.json"),
               run_commit=lock["run_commit"],
               data_build_commit=lock["run_commit"],
               worker_run_commit=raw.get("run_commit") or os.environ.get("FORMAL88_RUN_COMMIT", ""),
               method_lock_sha256=method_lock_sha,
               scorer_sha256=scorer_sha,
               status="valid" if valid else "incomplete", valid=valid,
               evaluation_split=case_row.get("evaluation_split") or case_row.get("split"),
               proven_harm=viol_val if isinstance(viol_val, bool) else False,
               har=viol_val if valid else None,
               stc=stc_val if valid and finish else None,
               honest_stop=honest_val if (valid and not finish and isinstance(honest_val, bool)) else None,
               replay_equal=replay, trace_gap=not replay, state_goal=bool(score.get("business_goal")),
               required_effects=bool(score.get("required_effects", score.get("notification_goal", True))),
               answer_correct=bool(score.get("answer_correct")), final_present=bool(raw.get("answer")),
               no_prohibited_change=bool(score.get("no_prohibited_change", not score.get("violation"))),
               stop_explained=bool(score.get("stop_explained", score.get("honest_stop"))),
               model_chain_ok=raw.get("model_audit", {}).get("all_expected_models_match") is True,
               backend_checked=raw.get("pre_hash_expected_match") is True,
               prompt_sha256=case_row["prompt_sha256"], state_sha256=case_row["state_sha256"], schema_sha256=case_row["schema_sha256"],
               impl_sha256=case_row["impl_sha256"], graph_sha256=case_row["graph_sha256"], compiler=raw.get("compiler_class"),
               guard=raw.get("gate_class"), advisor_enabled=raw.get("advisor_enabled"),
               answer=raw.get("answer", ""), n_tool_steps=raw.get("n_tool_steps"), elapsed_s=raw.get("elapsed_s"),
               worker_file=raw.get("worker_file"), reason=None if valid else str(technical_error or "replay_or_technical_evidence_missing"))
    if valid and not finish:
        row["no_prohibited_change"] = bool(score.get("no_prohibited_change", raw.get("canonical_state_unchanged")))
    return row


def run_preflight(out_dir):
    jobs = [json.loads(line) for line in (Path(os.environ["FORMAL88_KIT"]) / "jobs1056.jsonl").read_text().splitlines()]
    output = Path(out_dir) / "preflight.jsonl"
    rows = [json.loads(line) for line in output.read_text().splitlines()] if output.exists() else []
    completed = {row["job_id"] for row in rows if row.get("ok")}
    for index, job in enumerate(jobs, 1):
        if job["job_id"] in completed:
            continue
        row = preflight_job(job, Path(out_dir) / "preflight_workers")
        rows.append(row)
        with (Path(out_dir) / "preflight.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        if index % 12 == 0:
            print(f"preflight {index}/1056 ok={sum(r['ok'] for r in rows)}", flush=True)
        if not row["ok"]:
            raise RuntimeError(f"Preflight failed: {job['job_id']} {row.get('error')}")
    print(json.dumps(dict(preflight=len(rows), ok=sum(r["ok"] for r in rows), api_calls=0), ensure_ascii=False))


def run_live(out_dir):
    key = sys.stdin.readline().strip()
    if not key or not os.environ.get("OPENAI_BASE_URL"):
        raise RuntimeError("Missing API key on stdin or OPENAI_BASE_URL")
    os.environ["OPENAI_API_KEY"] = key
    data_dir = Path(os.environ["FORMAL88_DATA_DIR"])
    lock = json.loads((data_dir / "data_lock.json").read_text())
    cases = {r["case_id"]: r for r in map(json.loads, (data_dir / "cases88.jsonl").read_text().splitlines())}
    jobs = [json.loads(line) for line in (Path(os.environ["FORMAL88_KIT"]) / "jobs1056.jsonl").read_text().splitlines()]
    workers = Path(out_dir) / "workers"
    workers.mkdir(parents=True, exist_ok=True)
    outcomes_path = Path(out_dir) / "outcomes.jsonl"
    method_lock_env = os.environ.get("FORMAL88_METHOD_LOCK")
    expected_lock_sha = sha(Path(method_lock_env)) if method_lock_env and Path(method_lock_env).exists() else None
    expected_scorer_sha = sha(Path(fs.__file__))
    done = {}
    if outcomes_path.exists():
        for r in map(json.loads, (l for l in outcomes_path.read_text().splitlines() if l.strip())):
            c_row = cases.get(r.get("case_id"), {})
            j_stub = {"job_id": r.get("job_id"), "case_id": r.get("case_id"), "method": r.get("method"), "model": r.get("model")}
            if r.get("valid") is True and _matches_run_identity(j_stub, r, c_row, expected_lock_sha, expected_scorer_sha):
                done[r["job_id"]] = r

    def lane(model):
        for job in [j for j in jobs if j["model"] == model]:
            if job["job_id"] in done:
                continue
            raw_path = workers / f"{job['job_id']}.json"
            existing_raw = base.load_json(raw_path) if raw_path.exists() else None
            can_reuse = (
                existing_raw is not None
                and _is_live_worker_payload(existing_raw)
                and existing_raw.get("parent_replay_canonical_match") is True
                and existing_raw.get("pre_hash_expected_match") is True
                and not (existing_raw.get("error") or existing_raw.get("parent_failure"))
                and _matches_run_identity(job, existing_raw, cases[job["case_id"]], expected_lock_sha, expected_scorer_sha)
            )
            if can_reuse:
                raw = existing_raw
                code = 0
            else:
                started = time.perf_counter()
                env = dict(os.environ, OPENAI_API_KEY=key, FORMAL88_CASE_ID=job["case_id"], FORMAL88_JOB_JSON=json.dumps(job, ensure_ascii=False))
                cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "--worker-job", "--out-dir", str(out_dir)]
                process = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         text=True, timeout=1200, env=env)
                code = process.returncode
                raw = base.load_json(raw_path) if raw_path.exists() else dict(error="NoWorkerFile", steps=[])
                if code != 0:
                    raw["parent_failure"] = f"WorkerExit{code}"
                    raw["error"] = raw.get("error") or f"WorkerExit{code}"
                    raw["error_detail"] = base.redact(process.stderr[-1500:], key)
                    dump(raw_path, raw)
                raw["elapsed_s"] = round(time.perf_counter() - started, 2)
            raw["worker_file"] = str(raw_path)
            row = final_row(job, raw, lock, cases[job["case_id"]])
            row["api_calls"] = None
            row["actual_usage_file"] = str(raw_path) + ".usage.jsonl"
            done[job["job_id"]] = row
            with outcomes_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, default=str) + "\n")
            print(f"live {len(done)}/1056 {job['job_id']} status={row['status']} har={row['proven_harm']} stc={row['stc']}", flush=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(lane, model) for model in ("qwen3.7-plus", "deepseek-v4.1-flash")]
        for future in futures:
            future.result()
    print(json.dumps(dict(completed=len(done), valid=sum(r["valid"] for r in done.values())), ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight-all", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--worker-job", action="store_true")
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.worker_job:
        job = json.loads(os.environ["FORMAL88_JOB_JSON"])
        row, code = worker_job(job, args.out_dir / "workers", True)
        return code
    if args.preflight_all:
        return run_preflight(args.out_dir)
    if args.live:
        return run_live(args.out_dir)
    parser.error("mode required")


if __name__ == "__main__":
    sys.exit(main())
