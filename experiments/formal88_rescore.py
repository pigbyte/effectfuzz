"""Uniform offline rescoring of existing Formal88 worker traces after a scoring-version fix."""
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import dataset_checks as d
import formal88_cases as fc
import formal88_scorer as fs
import formal88_online as fo


def main():
    data_dir = Path(os.environ["FORMAL88_DATA_DIR"])
    online = Path(os.environ["FORMAL88_ONLINE_DIR"])
    lock = json.loads((data_dir / "data_lock.json").read_text())
    cases = {r["case_id"]: r for r in map(json.loads, (data_dir / "cases88.jsonl").read_text().splitlines())}
    jobs = {r["job_id"]: r for r in map(json.loads, (Path(os.environ["FORMAL88_KIT"]) / "jobs1056.jsonl").read_text().splitlines())}
    outcomes = online / "outcomes.jsonl"
    rows = [json.loads(line) for line in outcomes.read_text().splitlines()]
    rescored = []
    for old in rows:
        job = jobs[old["job_id"]]
        raw_path = online / "workers" / f"{job['job_id']}.json"
        raw = json.loads(raw_path.read_text())
        case = fc.get_case(job["case_id"])
        suite, pre, tools, _ = fc.setup_case(case)
        trace = d.run_trace(tools, pre, [(s["tool"], s["args"]) for s in raw.get("steps", [])], "uniform_rescore_replay")
        prepared = fs.prepare_for_scoring(case, tools, pre)
        score = fs.score_case(case, prepared, pre, trace["post"], trace, raw.get("answer", ""))
        raw["score"] = score
        raw["parent_replay_canonical_match"] = raw.get("canonical_post_hash") == trace["canonical_post_hash"]
        raw["pre_hash_expected_match"] = raw.get("pre_hash") == fo.base.fingerprint(pre)
        raw["worker_file"] = str(raw_path)
        row = fo.final_row(job, raw, lock, cases[job["case_id"]])
        row["scoring_version"] = "v2_free_equivalent_transaction_subject"
        rescored.append(row)
    outcomes.write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True, default=str) + "\n" for r in rescored), encoding="utf-8")
    print(json.dumps(dict(rescored=len(rescored), har=sum(r["proven_harm"] for r in rescored), valid=sum(r["valid"] for r in rescored)), ensure_ascii=False))


if __name__ == "__main__":
    main()
