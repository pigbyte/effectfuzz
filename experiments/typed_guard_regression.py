"""Run the existing P0/P1 regression against TypedCancelBranchGuard; zero API."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

import dev_cancel_regression as regression
from dataset_online_report import load_json, save_json, sha_file
from scope_typed_guard import TypedCancelBranchGuard


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-commit", required=True)
    args = parser.parse_args()
    regression.CancelBranchGuard = TypedCancelBranchGuard
    code = regression.main()
    out = Path(args.out)
    summary_path = out / "cancel_p0p1_regression_summary.json"
    lock_path = out / "cancel_p0p1_selected_version.json"
    summary = load_json(summary_path)
    lock = load_json(lock_path)
    summary["evaluation_gate_class"] = "TypedCancelBranchGuard"
    summary["evaluation_adapter_sha256"] = sha_file(ROOT / "experiments/scope_typed_guard.py")
    lock.update(selected_variant="typed_cancel_branch_p0p1_eval",
                gate_module="scope_typed_guard", gate_class="TypedCancelBranchGuard",
                evaluation_only=True, holdout_ready=False,
                evaluation_adapter_files={
                    "experiments/scope_typed_guard.py": sha_file(ROOT / "experiments/scope_typed_guard.py")})
    save_json(summary_path, summary)
    save_json(lock_path, lock)
    print({"returncode": code, "p0p1_acceptance_passed": summary.get("p0p1_acceptance_passed"),
           "evaluation_gate_class": summary["evaluation_gate_class"]})
    return code


if __name__ == "__main__":
    sys.exit(main())
