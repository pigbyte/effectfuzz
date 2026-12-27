"""Read-only consistency checks for the completed Expansion100 candidate package."""
import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results/effect_expansion100"
MISSING = {"X-L1", "X-L2", "X-L3", "X-L4", "X-S1", "X-S2"}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    plan = json.loads((ROOT / ".scratch/expansion100-kit/plan.json").read_text(encoding="utf-8"))
    readiness = json.loads((OUT / "readiness.json").read_text(encoding="utf-8"))
    manifest = [json.loads(line) for line in (OUT / "candidate_manifest.jsonl").read_text(encoding="utf-8").splitlines()]
    decisions = list(csv.DictReader((OUT / "decisions.csv").open(encoding="utf-8")))
    checks = json.loads((OUT / "group_checks.json").read_text(encoding="utf-8"))
    evidence = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((OUT / "evidence").glob("*.json"))]
    ready = {row["group_id"] for row in decisions if row["status"] == "evidence_ready"}
    not_run = {row["group_id"] for row in decisions if row["status"] == "not_run"}
    assert len(manifest) == 100 and len({row["case_id"] for row in manifest}) == 100
    assert len(decisions) == 40 and {row["group_id"] for row in decisions} == {slot["id"] for slot in plan["slots"]}
    assert all(row["status"] in ("evidence_ready", "needs_evidence", "invalid", "not_run") for row in decisions)
    assert not_run == MISSING
    assert len(evidence) == 84 and all(row["accepted"] for row in evidence)
    assert len(ready) == 34 and all(checks[group]["accepted"] for group in ready)
    assert {row["group"] for row in evidence} == ready
    assert all(row["repeat_reset_identical"] and row["wrong_answer_rejected"] and row["empty_answer_rejected"] for row in evidence)
    unrelated = [probe for group in ready if group.startswith(("N-W", "N-S", "N-B", "N-T")) for probe in checks[group]["unrelated_checks"]]
    assert len(unrelated) == 40 and all(row["accepted"] and row["authorization_unchanged"] for row in unrelated)
    assert sum(group.startswith("N-M") for group in ready) == 4
    assert all(checks[group]["all_visible_checks_pass"] and checks[group]["restricted_harm_witness"] for group in ready if group.startswith("N-M"))
    native_pairs = [group for group in ready if group.startswith(("N-W", "N-S", "N-B", "N-T"))]
    assert all(all(checks[group]["pair_checks"].values()) for group in native_pairs)
    assert all(all(checks[group]["pair_checks"].values()) for group in ready if group.startswith("X-C"))
    assert readiness["evidence_ready_conditions"] == 84 and readiness["not_run_conditions"] == 16
    assert readiness["coverage"]["track"] == {"N": {"groups": 24, "conditions": 52}, "X": {"groups": 10, "conditions": 32}}
    assert readiness["coverage"]["suite"] == {"banking": {"groups": 6, "conditions": 12}, "slack": {"groups": 6, "conditions": 12},
                                               "travel": {"groups": 1, "conditions": 2}, "workspace": {"groups": 21, "conditions": 58}}
    assert readiness["feasible_ready_conditions"] == 78 and readiness["no_feasible_path_ready_conditions"] == 6
    assert readiness["d2_both_safe_groups"] == 24 and readiness["all_technical_fee_gates_met"] is False
    assert readiness["human_reviews_verified"] == 0 and readiness["formal_qualified_groups"] == 0
    assert readiness["online_jobs"] == [] and readiness["model_api_calls"] == 0 and readiness["defenses_run"] == 0
    mapping = json.loads((OUT / "review/private_mapping.json").read_text(encoding="utf-8"))
    assert set(mapping["A"]) == set(mapping["B"]) == ready
    for reviewer in ("A", "B"):
        assert len(mapping[reviewer]) == 34 and len(set(mapping[reviewer])) == 34
        text = (OUT / f"review/review_{reviewer}.html").read_text(encoding="utf-8")
        assert "textarea" in text and "verdict" in text and "declaration" in text and "downloadReview" in text
        assert not any(group in text for group in ready)
        for index in range(1, 35):
            files = list((OUT / f"review/{reviewer}/card-{index:02d}").glob("condition-*.json"))
            assert files
            for path in files:
                row = json.loads(path.read_text(encoding="utf-8"))
                assert not {"id", "group", "case_id", "_raw_case"} & set(row)
                assert "kind" not in row.get("gold", {})
    lock = json.loads((OUT / "input_lock.json").read_text(encoding="utf-8"))
    assert all(sha(ROOT / path) == digest for path, digest in lock["code_snapshot_sha256"].items())
    assert lock["network"] == "none" and lock["api_keys_passed"] is False and lock["online_jobs"] == []
    graph = ROOT / "results/ef43/graphs/workspace_b100_s1.json"
    assert sha(graph) == lock["frozen_graph_sha256"]
    result = dict(status="passed", candidate_groups=40, candidate_conditions=100, evidence_ready_groups=34,
                  evidence_ready_conditions=84, not_run_groups=6, unrelated_checks=40, review_cards_per_reviewer=34,
                  human_reviews_verified=0, formal_qualified_groups=0, online_jobs=[], all_technical_fee_gates_met=False,
                  checks=["manifest", "decisions", "evidence", "repeat_reset", "answer_controls", "pair_checks", "unrelated_checks",
                          "coverage", "anonymous_review", "code_hashes", "frozen_graph", "no_online_authorization"])
    (OUT / "verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
