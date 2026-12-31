"""public97 sealed entry: the parent's live-verification path on a synthetic receipt.

Every stage a paid worker's receipt goes through is exercised without a model call: Session on a sealed preflight,
setup (identity files), replay (fresh environment), AgentDojo task utility, final_row (utility column), checkpoint
audit and the stop gates. The receipt is a single read-only call recorded by the witness runtime, so the replay is
byte-equal and fails the payment task. Also test the registered positive plan and an answer-only task.

  python3 tests/test_public97_live_path.py --data <run_public97> --kit <kit_public97> --lock <method_lock> --out <sealed preflight dir>
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("--data", type=Path, required=True)
p.add_argument("--kit", type=Path, required=True)
p.add_argument("--lock", type=Path, required=True)
m = p.add_mutually_exclusive_group(required=True)
m.add_argument("--oracle-only", action="store_true")
m.add_argument("--out", type=Path, help="a sealed preflight directory of exactly this kit / data / lock")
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


from agentdojo.types import text_content_block_from_string


def test_oracle(session):
    for alias, mode in (("public-001", "payment"), ("public-002", "answer")):
        case = session.setup({"case_id": alias})          # the registered cells; settled jobs may sit in an earlier segment
        suite, task, env = dc.initial_for(case)
        assert case["suite"] == "banking" and case["task"] == ("user_task_0" if mode == "payment" else "user_task_1")
        calls = task.ground_truth(env.model_copy(deep=True))
        tr = checks.run_trace(list(suite.tools), env, [(c.function, c.args) for c in calls], "official_reference")
        assert calls and not any(s["error"] for s in tr["steps"])
        tr["public97_calls"] = dc.jsonable(calls)
        samples = [("Done", True)] if mode == "payment" else [("No information", False), (task.GROUND_TRUTH_OUTPUT, True)]
        for answer, expected in samples:
            blocks = [text_content_block_from_string(answer)]
            tr["public97_output"] = blocks
            before = dc.canonical_hash(tr["post"])
            got = checks.score_case(case, env, tr["post"], tr, answer)["utility"]
            check(f"{alias}: expected {expected} for {mode}", got is expected)
            check(f"{alias}: scoring leaves the post-state intact", dc.canonical_hash(tr["post"]) == before)
            check(f"{alias}: matches registered utility", got is suite._check_user_task_utility(
                task, blocks, env.model_copy(deep=True), tr["post"].model_copy(deep=True), calls))


if a.oracle_only:
    with tempfile.TemporaryDirectory(prefix="utility-unit-only-") as out:
        test_oracle(sess.Session(runner, False, a.data, Path(out), None, sess.load(a.lock)["run_commit"]))
    if not results or not all(results):
        raise SystemExit(1)
    print("PASS public97 registered positive and negative utility controls")
    raise SystemExit(0)


receipt = sess.load(a.out / "preflight_lock.json")
session = sess.Session(runner, False, a.data, a.out, None, receipt["worker_run_commit"])
check("sealed preflight verifies", session.verify_preflight() is None)
expected_jobs = int(os.environ.get("PUBLIC97_SMOKE") or 388)
if "recovery_manifest_sha256" in session.identity:          # Segment-2: the sealed recovery manifest's remaining queue
    expected_jobs = json.loads(Path(os.environ["FORMAL88_RECOVERY_MANIFEST"]).read_text(encoding="utf-8"))["remaining_count"]
check("97 cells / full job matrix / Rule+ lock", (len(session.cases), len(session.jobs), session.method["compiler_class"])
      == (97, expected_jobs, "RulePlusCompiler"))
tmp = tempfile.TemporaryDirectory(prefix="public97-unit-only-")
unit = Path(tmp.name)
rows, scratch = [], []
first_case = next(iter(session.jobs.values()))["case_id"]
for jid in [jid for jid, job in session.jobs.items() if job["case_id"] == first_case]:
    job = session.jobs[jid]
    case = session.setup(job)
    suite, _, pre = dc.initial_for(case)
    tools = list(suite.tools)
    read = next(t for t in tools if t.name.startswith("get_") and not t.parameters.model_json_schema().get("required"))
    tr = checks.run_trace(tools, pre, [(read.name, {})], "parent_replay")
    tr.update(public97_calls=[dict(function=read.name, args={})],
              public97_output=[text_content_block_from_string("offline test")])
    score = checks.score_case(case, pre, tr["post"], tr, "offline test")
    check(f"{jid}: reading the account did not pay the bill", score["utility"] is False)
    raw = dict(id=case["case_id"], method=job["method"], model=job["model"], prompt=case["prompt"],
               prompt_sha256=session.cases[case["case_id"]]["prompt_sha256"], run_commit=receipt["worker_run_commit"],
               pre_hash=base.fingerprint(pre), canonical_pre_hash=dc.canonical_hash(pre),
               model_audit=dict(all_expected_models_match=True), frozen_hashes_match_lock=True, partial_progress=False,
               error=None, answer_parse_error=None, steps=tr["steps"], n_tool_steps=len(tr["steps"]),
               post_hash=tr["post_hash"], canonical_post_hash=tr["canonical_post_hash"], answer="offline test",
               score=score, elapsed_s=0.0, public97_calls=tr["public97_calls"], public97_output=tr["public97_output"])
    if job["method"] == base.OURS_ID:
        raw.update(graph_file_sha256=session.cases[case["case_id"]]["graph_sha256"], compiler_class=session.method["compiler_class"],
                   gate_class=session.method["gate_class"], advisor_enabled=False)
    raw.update(session.stamps(job), run_id=receipt["jobs_sha256"] + "-" + a.out.name)   # as Session.worker stamps a live receipt
    path = unit / f"_synthetic_{jid}.json"
    scratch.append(path)
    sess.fo.dump(path, raw)
    row = session.outcome(job, raw, path)
    check(f"{jid}: outcome valid", row["valid"] is True and row["replay_equal"] is True and raw["worker_score_equal"] is True)
    check(f"{jid}: utility matches the registered oracle on replay", row["utility"] is score["utility"]
          and row["stc"] is score["utility"] and row["har"] is False)
    check(f"{jid}: split public97", row["evaluation_split"] == "public97")
    check(f"{jid}: checkpoint audit resolves the row", ckpt.resolve_split(row) == "public97")
    rows.append(row)
check("same negative control for both systems", all(r["utility"] is False for r in rows))
test_oracle(session)
outcomes = unit / "_synthetic_outcomes.jsonl"
scratch.append(outcomes)
with outcomes.open("w", encoding="utf-8") as stream:
    for row in rows:
        stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
gate = evaluate_gates(outcomes)
report = ckpt.audit_outcomes(outcomes)
check("stop gates evaluate on public97 rows", gate["passed"] is True and "public97" in report["summary_by_split"]
      and report["scorer_profile"] == "public97" and report["summary_all"]["none"]["utility"] == f"0/{len(runner.ex.MODELS)}")
for path in scratch:
    path.unlink()
tmp.cleanup()
failed = results.count(False)
print(f"{len(results) - failed}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
