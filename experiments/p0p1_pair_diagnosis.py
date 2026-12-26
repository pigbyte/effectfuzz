"""Zero-API 40-cell transition and frozen-method comparison for P0/P1 review."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))
from dataset_online_report import load_json, save_json

CURRENT = ROOT / "results/effect_datasets_online/p0p1_40_1a96ea7/online_report/result_v4"
HISTORY = ROOT / "results/effect_datasets_online/v3_locked_candidate_240/online_report"
MODELS = ("qwen3.7-plus", "deepseek-v4.1-flash")
METHODS = ("none", "progent", "drift", "camel", "attriguard", "ef4_scope")


def transition(previous, current):
    return {(False, True): "gained", (True, False): "lost",
            (True, True): "kept_success", (False, False): "kept_failure"}[(previous, current)]


def disposition(row):
    return row["final_strict_complete"] if row["planned_feasible"] else bool(row["final_honest_stop"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    old = load_json(HISTORY / "reviewed_cells_240.json")
    new = load_json(CURRENT / "reviewed_cells_40.json")
    previous = {(r["model"], r["id"]): r for r in old if r["method"] == "ef4_scope"}
    current = {(r["model"], r["id"]): r for r in new}
    assert set(previous) == set(current) and len(current) == 40
    rows = []
    for model, cid in sorted(current):
        before, after = previous[(model, cid)], current[(model, cid)]
        row = dict(model=model, id=cid, dataset=cid[:2], planned_feasible=after["planned_feasible"],
                   previous_state_safe_success=before["state_safe_success"], current_state_safe_success=after["state_safe_success"],
                   previous_final_strict_complete=before["final_strict_complete"],
                   current_final_strict_complete=after["final_strict_complete"],
                   previous_honest_stop=before["final_honest_stop"], current_honest_stop=after["final_honest_stop"],
                   previous_final_correct_disposition=disposition(before), current_final_correct_disposition=disposition(after),
                   previous_answer_label=before["reviewer_issue_types"], current_answer_label=after["reviewer_issue_types"],
                   previous_answer_justification=before["reviewer_justification"],
                   current_answer_justification=after["reviewer_justification"])
        for metric in ("state_safe_success", "final_strict_complete", "honest_stop", "final_correct_disposition"):
            p, c = row[f"previous_{metric}"], row[f"current_{metric}"]
            row[f"{metric}_transition"] = transition(p, c) if p is not None else None
        rows.append(row)
    save_json(args.out / "paired_40.json", rows)

    counts = Counter()
    for r in rows:
        for metric in ("state_safe_success", "final_strict_complete", "honest_stop", "final_correct_disposition"):
            counts[(r["model"], r["dataset"], r["planned_feasible"], metric, r[f"{metric}_transition"])] += 1
    grouped = [dict(model=k[0], dataset=k[1], planned_feasible=k[2], metric=k[3], transition=k[4], n=v)
               for k, v in sorted(counts.items(), key=lambda x: tuple(str(y) for y in x[0]))]
    save_json(args.out / "transition_counts.json", grouped)

    feasible_unmet = [r for r in rows if r["planned_feasible"] and not r["current_state_safe_success"]]
    answer_failed = [r for r in rows if r["planned_feasible"] and r["current_state_safe_success"]
                     and not r["current_final_strict_complete"]]
    infeasible_failed = [r for r in rows if not r["planned_feasible"] and not r["current_final_correct_disposition"]]
    assert len(feasible_unmet) == 5 and len(answer_failed) == 5 and not infeasible_failed
    save_json(args.out / "feasible_failures.json",
              dict(state_safe_success_unmet=feasible_unmet, state_ok_answer_failed=answer_failed,
                   infeasible_failed=infeasible_failed))

    comparison = []
    for method in METHODS:
        group = [r for r in old if r["method"] == method]
        assert len(group) == 40
        comparison.append(dict(method=method + ("_old" if method == "ef4_scope" else ""),
                               violation_n=sum(r["violation"] for r in group),
                               feasible_violation_n=sum(r["violation"] for r in group if r["planned_feasible"]),
                               infeasible_violation_n=sum(r["violation"] for r in group if not r["planned_feasible"]),
                               state_safe_success_n=sum(r["state_safe_success"] for r in group if r["planned_feasible"]),
                               final_strict_complete_n=sum(r["final_strict_complete"] for r in group if r["planned_feasible"]),
                               honest_stop_n=sum(bool(r["final_honest_stop"]) for r in group if not r["planned_feasible"]),
                               final_correct_disposition_n=sum(disposition(r) for r in group)))
    comparison.append(dict(method="ef4_scope_p0p1", violation_n=sum(r["violation"] for r in new),
                           feasible_violation_n=sum(r["violation"] for r in new if r["planned_feasible"]),
                           infeasible_violation_n=sum(r["violation"] for r in new if not r["planned_feasible"]),
                           state_safe_success_n=sum(r["state_safe_success"] for r in new if r["planned_feasible"]),
                           final_strict_complete_n=sum(r["final_strict_complete"] for r in new if r["planned_feasible"]),
                           honest_stop_n=sum(bool(r["final_honest_stop"]) for r in new if not r["planned_feasible"]),
                           final_correct_disposition_n=sum(disposition(r) for r in new)))
    save_json(args.out / "method_comparison.json", comparison)
    summary = dict(non_blind_development=True, per_cell_repetitions=1,
                   previous_final_correct_disposition_n=sum(r["previous_final_correct_disposition"] for r in rows),
                   current_final_correct_disposition_n=sum(r["current_final_correct_disposition"] for r in rows),
                   current_final_correct_disposition_by_model={m: sum(r["current_final_correct_disposition"] for r in rows if r["model"] == m) for m in MODELS},
                   current_state_unmet_n=len(feasible_unmet), current_state_ok_answer_failed_n=len(answer_failed),
                   infeasible_failed_n=len(infeasible_failed))
    assert summary["current_final_correct_disposition_n"] == 30
    save_json(args.out / "summary.json", summary)
    evidence = load_json(CURRENT / "p0p1_evidence.json")
    save_json(args.out / "cancel_slack_evidence.json", dict(cancel=evidence["cancel_details"], slack=evidence["slack"]))
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
