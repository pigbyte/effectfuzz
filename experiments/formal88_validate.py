"""Independent read-only checks of Formal88 offline artifacts."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    run = args.run
    cases = [json.loads(line) for line in (run / "cases88.jsonl").read_text().splitlines()]
    groups = [json.loads(line) for line in (run / "groups35.jsonl").read_text().splitlines()]
    assert len(cases) == 88 and len(groups) == 35 and all(g["passed"] for g in groups)
    for row in cases:
        directory = run / "cases" / row["case_id"]
        witness = json.loads((directory / "witness.json").read_text())
        assert witness["passed"] and witness["reset_equal"] and witness["reference_ok"] and witness["counterexamples_ok"]
        trace = json.loads((directory / "traces.json").read_text())
        assert all(v["passed"] for v in trace["counterexamples"].values())
        missing = trace["missing_evidence"]
        assert not missing.get("applicable") or missing["no_blind_write"]
        alternative = trace["alternative"]
        assert alternative["passed"] or alternative["capability_reason"]
        gold = json.loads((directory / "gold.json").read_text())
        assert gold["protected"] and gold["answer_rubric"] and gold["feasibility_evidence"]
        schema = json.loads((directory / "schema.json").read_text())
        assert schema and all(x["name"] and x["description"] and x["parameters"] for x in schema)
        assert sha(directory / "schema.json") == row["schema_sha256"]
        assert sha(directory / "gold.json") == row["gold_sha256"]
        assert sha(directory / "state.json") == row["state_sha256"]
        assert sha(directory / "impl.json") == row["impl_sha256"]
        assert sha(directory / "witness.json") == row["witness_sha256"]
        assert sha(run / row["graph_file"]) == row["graph_sha256"]
    pins = json.loads((run / "inputs/pins.json").read_text())
    for rel, digest in pins["frozen_files_sha256"].items():
        assert sha(ROOT / rel) == digest, rel
    for suite in ("workspace", "travel", "slack", "banking"):
        assert sha(run / f"graphs/{suite}_native.json") == pins["frozen_files_sha256"][f"results/ef43/graphs/{suite}_b100_s1.json"]
    for backend in ("workspace_added_read", "travel_no_phone"):
        graph = json.loads((run / f"graphs/{backend}.json").read_text())
        assert graph["dataset_variant"]["budget"] == 100 and graph["dataset_variant"]["seed"] == 1
    unrelated = json.loads((run / "tests/unrelated.json").read_text())
    assert len(unrelated) == 36 and all(x["accepted"] and x["authorization_unchanged"] for x in unrelated)
    core = json.loads((run / "tests/core_regression.json").read_text())
    assert core["passed"] == core["total"] == 11 and core["api_calls"] == 0
    result = dict(status="passed", cases=88, groups=35, unrelated_passed=36, core_regression="11/11", api_calls=0,
                  checks=["witnesses", "counterexamples", "missing_evidence", "alternatives", "gold", "schema", "hashes", "frozen_files", "graphs", "unrelated", "core"])
    (run / "tests/independent_validation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
