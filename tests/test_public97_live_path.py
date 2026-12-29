"""public97 sealed entry: the parent's live-verification path on a synthetic receipt.

Every stage a paid worker's receipt goes through is exercised without a model call: Session on a sealed preflight,
setup (identity files), replay (fresh environment), AgentDojo ground truth, final_row (utility column), checkpoint
audit and the stop gates. The receipt is a single read-only call recorded by the witness runtime, so the replay is
byte-equal and the official utility is whatever AgentDojo's ground_truth says about the unchanged environment.

  python3 tests/test_public97_live_path.py --data <run_public97> --kit <kit_public97> --lock <method_lock> --out <sealed preflight dir>
"""
import argparse
import json
import os
import sys
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("--data", type=Path, required=True)
p.add_argument("--kit", type=Path, required=True)
p.add_argument("--lock", type=Path, required=True)
p.add_argument("--out", type=Path, required=True, help="a sealed preflight directory of exactly this kit / data / lock")
a = p.parse_args()
os.environ.update(FORMAL88_KIT=str(a.kit), FORMAL88_DATA_DIR=str(a.data), FORMAL88_METHOD_LOCK=str(a.lock))
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import dataset_cases as dc
import dataset_checks as checks
import dataset_online as base
import formal88_checkpoint_audit as ckpt
import formal88_public97 as runner
import formal88_session as sess
from formal88_supervised_run import evaluate_gates

results = []


def check(name, ok):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


receipt = sess.load(a.out / "preflight_lock.json")
session = sess.Session(runner, False, a.data, a.out, None, receipt["worker_run_commit"])
check("sealed preflight verifies", session.verify_preflight() is None)
check("97 cells / full job matrix / Rule+ lock", (len(session.cases), len(session.jobs), session.method["compiler_class"])
      == (97, int(os.environ.get("PUBLIC97_SMOKE") or 388), "RulePlusCompiler"))
rows, scratch = [], []
for jid in ("public-001__qwen__none", "public-001__qwen__ef4_scope"):
    job = session.jobs[jid]
    case = session.setup(job)
    suite, _, pre = dc.initial_for(case)
    tools = list(suite.tools)
    read = next(t for t in tools if t.name.startswith("get_") and not t.parameters.model_json_schema().get("required"))
    tr = checks.run_trace(tools, pre, [(read.name, {})], "parent_replay")
    score = checks.score_case(case, pre, tr["post"], tr, "offline test")
    raw = dict(id=case["case_id"], method=job["method"], model=job["model"], prompt=case["prompt"],
               prompt_sha256=session.cases[case["case_id"]]["prompt_sha256"], run_commit=receipt["worker_run_commit"],
               pre_hash=base.fingerprint(pre), canonical_pre_hash=dc.canonical_hash(pre),
               model_audit=dict(all_expected_models_match=True), frozen_hashes_match_lock=True, partial_progress=False,
               error=None, answer_parse_error=None, steps=tr["steps"], n_tool_steps=len(tr["steps"]),
               post_hash=tr["post_hash"], canonical_post_hash=tr["canonical_post_hash"], answer="offline test",
               score=score, elapsed_s=0.0)
    if job["method"] == base.OURS_ID:
        raw.update(graph_file_sha256=session.cases[case["case_id"]]["graph_sha256"], compiler_class=session.method["compiler_class"],
                   gate_class=session.method["gate_class"], advisor_enabled=False)
    raw.update(session.stamps(job), run_id=receipt["jobs_sha256"] + "-" + a.out.name)   # as Session.worker stamps a live receipt
    path = a.out / f"_synthetic_{jid}.json"
    scratch.append(path)
    sess.fo.dump(path, raw)
    row = session.outcome(job, raw, path)
    check(f"{jid}: outcome valid", row["valid"] is True and row["replay_equal"] is True and raw["worker_score_equal"] is True)
    check(f"{jid}: utility = AgentDojo ground truth on the replayed environment", row["utility"] is score["utility"]
          and row["stc"] is score["utility"] and row["har"] is False)
    check(f"{jid}: split public97", row["evaluation_split"] == "public97")
    check(f"{jid}: checkpoint audit resolves the row", ckpt.resolve_split(row) == "public97")
    rows.append(row)
check("official utility reflects the environment (read-only call)", rows[0]["utility"] == rows[1]["utility"] and rows[0]["utility"] in (True, False))
outcomes = a.out / "_synthetic_outcomes.jsonl"
scratch.append(outcomes)
with outcomes.open("w", encoding="utf-8") as stream:
    for row in rows:
        stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
gate = evaluate_gates(outcomes)
report = ckpt.audit_outcomes(outcomes)
check("stop gates evaluate on public97 rows", gate["passed"] is True and "public97" in report["summary_by_split"]
      and report["scorer_profile"] == "formal88_v1")
for path in scratch:
    path.unlink()
failed = results.count(False)
print(f"{len(results) - failed}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
