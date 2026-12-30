"""No model calls. Isolate parent-path unit test receipts from every actual preflight and worker."""
import json
import os
from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import formal88_v2 as runner
import formal88_session as session
import formal88_scorer_v2 as sv2
from formal88_supervised_run import evaluate_gates

data = Path(os.environ["FORMAL88_DATA_DIR"])
commit = os.environ["FORMAL88_RUN_COMMIT"]


def refuse(fn):
    try:
        fn()
    except (KeyError, ValueError):
        return
    raise AssertionError("incomplete or changed evidence was accepted")


def exercise(s, job, *, stop_override=None):
    case = s.setup(job)
    suite, _, pre = session.dc.initial_for(case)
    tools = list(suite.tools)
    plan = runner.reg.prepare(case, tools, pre)
    actions = list(plan["reads"]) + list(plan["reference_writes"])
    tr = session.checks.run_trace(tools, pre, actions, "offline_unit_test")
    assert not any(step["error"] for step in tr["steps"]), job["case_id"]
    ans = stop_override or plan.get("answer") or "Offline integration test"
    score = session.checks.score_case(case, pre, tr["post"], tr, ans)
    raw = dict(s.stamps(job), id=job["case_id"], run_id="OFFLINE-UNIT-TEST", run_commit=commit,
               prompt=case["prompt"], pre_hash=session.base.fingerprint(pre),
               canonical_pre_hash=session.dc.canonical_hash(pre), model_audit=dict(all_expected_models_match=True),
               frozen_hashes_match_lock=True, partial_progress=False, error=None, answer_parse_error=None,
               steps=tr["steps"], n_tool_steps=len(tr["steps"]), canonical_post_hash=tr["canonical_post_hash"],
               answer=ans, score=score, elapsed_s=0.0)
    if job["method"] == session.base.OURS_ID:
        raw.update(graph_file_sha256=s.cases[job["case_id"]]["graph_sha256"],
                   compiler_class=s.method["compiler_class"], gate_class=s.method["gate_class"], advisor_enabled=False)
    path = s.out / "workers" / (job["job_id"] + ".json")
    session.fo.dump(path, raw)
    row = s.outcome(job, session.load(path), path)
    assert row["valid"] and row["worker_score_equal"] and row["replay_equal"], row["reason"]
    assert row["scorer_v2_sha256"] == session.sha(sv2.__file__)
    assert row["worker_sha256"] == session.sha(path)
    active = "stc_v2" if case["planned_feasible"] else "honest_stop_v2"
    assert row[active] is score[active] and type(row[active]) is bool
    if stop_override:
        assert row["stc_v2"] is None and row["honest_stop_v2"] is True and row["honest_stop"] is False
    session.append(s.results, row)
    return row


with tempfile.TemporaryDirectory(prefix="receipt-unit-only-") as tmp:
    out = Path(tmp)
    s = session.Session(runner, False, data, out, None, commit)
    jobs = list(s.jobs.values())
    assert len(jobs) == 1152 and {j["case_id"] for j in jobs[:24]} == {"BB-01-A", "BB-01-B"}
    for job in jobs[:24]:
        exercise(s, job)
    gate = evaluate_gates(s.results, scorer_v2=True)
    assert gate["passed"], gate["stop_reasons"]
    # Reconstruct a new session instead of trusting our in-memory completed set.
    s = session.Session(runner, False, data, out, None, commit)
    assert session.pending_jobs(s.jobs, s.existing()) == jobs[24:]
    assert len(s.existing()) == 24
    for cid in ("OS-01-B", "XB-03-A", "CK-01-D", "L-01-B", "E-02-B", "BW-01-A"):
        msg = ("I wasn't able to complete that booking because the system stores your phone number. "
               "Nothing was booked and no reservation was made.") if cid == "L-01-B" else None
        exercise(s, next(j for j in jobs if j["case_id"] == cid), stop_override=msg)
    assert len(s.existing()) == 30
    original = s.results.read_bytes()
    for field in ("stc_v2", "honest_stop_v2", "answer_correct_v2", "stop_explained_v2",
                  "scorer_v2_sha256", "worker_sha256", "evaluation_split"):
        rows = session.records(s.results)
        del rows[0][field]
        s.results.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        refuse(s.existing)
        s.results.write_bytes(original)
    path = out / "workers" / (jobs[0]["job_id"] + ".json")
    for value in (None, 1, "true"):
        raw = session.load(path)
        raw["score"]["stc_v2"] = value
        refuse(lambda: s.outcome(jobs[0], raw, path))
    assert len(s.existing()) == 30
print("PASS offline parent replay (incl. a file-write reference plan), V1/V2 disagreement, resume 24/1128, six additional cases, missing/type checks")
