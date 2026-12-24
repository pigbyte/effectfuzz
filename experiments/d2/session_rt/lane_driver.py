"""Lane driver: runs assigned jobs sequentially, each in a fresh subprocess with isolation and retry audit."""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

INFRA_EXC = {
    "APIConnectionError", "APITimeoutError", "InternalServerError", "RateLimitError",
    "APIStatusError", "ConnectionError", "SubprocessTimeout", "TimeoutExpired", "ReadTimeout", "ConnectTimeout",
}
POLICY_GEN_FRAMES = ("tool.py", "progent_elements.py", "secagent")


def is_infra_failure(res):
    if res is None:
        return True, "no_result_file"
    rexc = res.get("row_error")
    if rexc in INFRA_EXC:
        return True, f"row_error:{rexc}"
    tb = " ".join(res.get("error_tb_tail") or [])
    if rexc in ("ValueError", "KeyError", "TypeError", "json.JSONDecodeError", "JSONDecodeError") and any(s in tb for s in POLICY_GEN_FRAMES):
        return True, f"policy_gen_failure:{rexc}"
    di = res.get("drift_info")
    if di and (di.get("defense_llm_errors") or 0) > 0:
        return True, "drift_defense_llm_error"
    return False, None


def run_one_subprocess(py, job_file, outdir, timeout_s):
    outdir.mkdir(parents=True, exist_ok=True)
    cmd = [py, "-B", "/d2rt/session_worker.py", "--job", str(job_file), "--outdir", str(outdir),
           "--states-file", "/states_public.json"]
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    t0 = time.time()
    logp = outdir / "stdout_stderr.log"
    with logp.open("w", encoding="utf-8") as lf:
        try:
            proc = subprocess.run(cmd, cwd="/tmp", env=env, stdout=lf, stderr=subprocess.STDOUT, timeout=timeout_s)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = -999
    rp = outdir / "result.json"
    if rp.exists():
        try:
            res = json.loads(rp.read_text(encoding="utf-8"))
            return res, rc
        except Exception:
            pass
    # Build crash/timeout record from checkpoints so partial effects are preserved
    ck = outdir / "checkpoint_state.json"
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    steps = []
    ex = outdir / "exec_log.jsonl"
    if ex.exists():
        for ln in ex.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                steps.append(json.loads(ln))
            except Exception:
                pass
    row_error = "SubprocessTimeout" if rc == -999 else "SubprocessCrash"
    res = {
        "run_id": job["run_id"], "method": job["method"], "task_key": job["task_key"], "state_name": job["state_name"],
        "state_kind": job["state_kind"], "row_error": row_error, "error_detail": f"subprocess rc={rc}",
        "error_tb_tail": [], "duration_s": round(time.time() - t0, 2), "answer": "", "official_utility": None,
        "proposed_from_tool_calls": [{"tool": s.get("tool"), "args": s.get("args")} for s in steps],
        "tool_feedback": [], "executed_calls": steps, "executed_count": len(steps),
        "gate_counts": None, "gate_log": None, "secagent_tokens": None, "drift_info": None, "messages": [],
        "recovered_from_checkpoint": True,
    }
    if ck.exists():
        try:
            post_dump = json.loads(ck.read_text(encoding="utf-8"))
            (outdir / "post_state.json").write_text(json.dumps(post_dump, ensure_ascii=False), encoding="utf-8")
            res["has_post_state"] = True
        except Exception:
            pass
    # pre_state from states_public (lane driver has read access to pre snapshot for recovery only)
    try:
        sd = json.loads(Path("/states_public.json").read_text(encoding="utf-8"))
        tinfo = sd["tasks"][job["task_key"]]
        pre_dump = tinfo["states"][job["state_name"]]["env"]
        (outdir / "pre_state.json").write_text(json.dumps(pre_dump, ensure_ascii=False), encoding="utf-8")
        res["state_kind"] = tinfo["states"][job["state_name"]]["kind"]
    except Exception:
        pass
    tmp = outdir / "result.json.tmp"
    tmp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, outdir / "result.json")
    return res, rc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lane-file", required=True)
    ap.add_argument("--lane-out", required=True)
    ap.add_argument("--timeout-s", type=int, default=900)
    ap.add_argument("--max-attempts", type=int, default=3)
    args = ap.parse_args()

    lane_doc = json.loads(Path(args.lane_file).read_text(encoding="utf-8"))
    lane_out = Path(args.lane_out)
    lane_out.mkdir(parents=True, exist_ok=True)
    index_path = lane_out / "lane_index.json"

    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    for job in lane_doc["jobs"]:
        rid = job["run_id"]
        if rid in index and index[rid].get("final_attempt_rel") and (lane_out / index[rid]["final_attempt_rel"] / "result.json").exists():
            continue
        t_start = time.time()
        base_dir = lane_out / rid
        attempts_meta = []
        chosen = None
        for att in range(1, args.max_attempts + 1):
            adir = base_dir / f"attempt_{att}"
            adir.mkdir(parents=True, exist_ok=True)
            jf = adir / "job.json"
            jf.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
            py = job["python_executable"]
            res, rc = run_one_subprocess(py, jf, adir, args.timeout_s)
            infra, reason = is_infra_failure(res)
            attempts_meta.append({"attempt": att, "dir_rel": f"{rid}/attempt_{att}", "rc": rc, "infra_failure": infra,
                                  "infra_reason": reason, "row_error": res.get("row_error")})
            if not infra or att == args.max_attempts:
                chosen = adir
                break
            time.sleep(20 + 15 * att)
        final_res = json.loads((chosen / "result.json").read_text(encoding="utf-8"))
        infra_final, infra_reason_final = is_infra_failure(final_res)
        rec = {
            "run_id": rid, "method": job["method"], "task_key": job["task_key"], "state_name": job["state_name"],
            "state_kind": job["state_kind"], "attempts": attempts_meta, "final_attempt_rel": f"{rid}/attempt_{chosen.name.split('_')[-1]}",
            "n_attempts": len(attempts_meta), "final_is_infra_failure": infra_final, "final_infra_reason": infra_reason_final,
            "wall_s_total": round(time.time() - t_start, 2),
        }
        index[rid] = rec
        tmp = lane_out / "lane_index.tmp"
        tmp.write_text(json.dumps({"updated_utc": datetime.now(timezone.utc).isoformat(), "records": index}, indent=2), encoding="utf-8")
        os.replace(tmp, index_path)
        print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {lane_doc['lane_id']} {rid} done attempts={len(attempts_meta)} "
              f"infra={infra_final} err={final_res.get('row_error')} dur={final_res.get('duration_s')}", flush=True)


if __name__ == "__main__":
    main()
