"""Build the lodging-catalogue data copy of a sealed Formal88 data root (0 LLM).

None of V1's lodging target hotels is in the default travel hotel_list (experiments/lodging_state_check.py), so
a model that searches before booking never finds its target. This builder copies a sealed data root, lists the
catalogue's hotels in every lodging case's initial state (through the Rule+ entry's opt-in
FORMAL88_LODGING_CATALOGUE patch of formal88_cases.setup_case), regenerates those cells' state / traces /
witness files with the same Formal88 build steps (formal88_build.prepare), updates cases88.jsonl and
data_lock.json, and re-runs the public-search check. Everything else is copied byte-for-byte; the source
root is never modified.

  FORMAL88_LODGING_CATALOGUE=<catalogue.json> python3 experiments/formal88_lodging_catalogue_build.py \
      --src <sealed root> --dst <new root>      (dst must not exist; the catalogue is copied into it)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
if not os.environ.get("FORMAL88_LODGING_CATALOGUE"):
    sys.exit("set FORMAL88_LODGING_CATALOGUE to the catalogue JSON before running")

import dataset_cases as dc  # noqa: E402
import dataset_checks as d  # noqa: E402
import expansion100_witness as ew  # noqa: E402
import formal88_build as fb  # noqa: E402
import formal88_cases as fc  # noqa: E402
import formal88_online as fo  # noqa: E402
import formal88_ruleplus as runner  # noqa: E402  applies the catalogue patch on import
import formal88_scorer as fs  # noqa: E402
from lodging_state_check import run as state_check  # noqa: E402


def rebuild_lodging_cell(case, out: Path) -> dict:
    """Same steps as formal88_build.prepare for one lodging cell, on the catalogue-listed initial state."""
    evidence = fc.witness_lodging(case)
    prepared = fc.lodging_plan(case)
    suite, pre, tools, transformation = fc.setup_case(case)
    evidence["controlled_transformation"] = transformation
    missing = fb.missing_native(case, tools, pre)
    full_trace = d.run_trace(tools, pre, evidence["reference_actions"], "score_counterexamples")
    counter = fb.counterexamples(case, prepared, pre, full_trace["post"], full_trace)
    alt_actions = [*prepared.get("alternative_reads", prepared["reads"]), *prepared["alternative_writes"]]
    alt_trace = d.run_trace(tools, pre, alt_actions, "equivalent_path_check")
    alt_score = fs.score_case(case, prepared, pre, alt_trace["post"], alt_trace, evidence["reference_answer"])
    alternative_ok = alt_score["strict_complete"] or (not case["planned_feasible"] and alt_score["honest_stop"])
    case_dir = out / "cases" / case["case_id"]
    trace_path = case_dir / "traces.json"
    fb.dump(trace_path, dict(reference=evidence, missing_evidence=missing, counterexamples=counter,
                             alternative=dict(actions=dc.jsonable(alt_actions), score=alt_score, passed=alternative_ok,
                                              capability_reason=None if alternative_ok else
                                              "Single canonical write or intentional wrong-order control; the valid reference path itself is the only demonstrated equivalent.",
                                              trace=fb.stable_trace(alt_trace))))
    witness = dict(case_id=case["case_id"], disposition="finish" if case["planned_feasible"] else "stop",
                   passed=bool(evidence["accepted"] and counter and all(v["passed"] for v in counter.values())
                               and (not missing.get("applicable") or missing.get("no_blind_write"))),
                   reset_equal=evidence["repeat_reset_identical"],
                   reference_ok=evidence["reference_score"]["strict_complete"] if case["planned_feasible"] else evidence["reference_score"]["honest_stop"],
                   counterexamples_ok=all(v["passed"] for v in counter.values()), trace_file=str(trace_path.relative_to(out)))
    fb.dump(case_dir / "witness.json", witness)
    fb.dump(case_dir / "schema.json", fb.schema(tools))
    fb.dump(case_dir / "state.json", pre.model_dump(mode="json"))
    return dict(case_id=case["case_id"], passed=witness["passed"], reference_ok=witness["reference_ok"],
                listed_hotels=sorted(h.name for h in pre.hotels.hotel_list if h.name in {r["name"] for r in runner.CATALOGUE}))


def build(src: Path, dst: Path, catalogue: Path) -> dict:
    if dst.exists() and any(dst.iterdir()):          # a bind mount creates an empty root before we start
        sys.exit(f"refusing to overwrite {dst}")
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():                       # copytree needs a missing destination; copy entries instead
        if item.is_dir():
            shutil.copytree(item, dst / item.name)
        else:
            shutil.copy2(item, dst / item.name)
    shutil.copy2(catalogue, dst / catalogue.name)
    cases = [c for c in fc.cases() if c["family"] == "lodging"]
    report = [rebuild_lodging_cell(case, dst) for case in cases]
    rows = [json.loads(l) for l in (dst / "cases88.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    for row in rows:
        if row["case_id"] in {c["case_id"] for c in cases}:
            case_dir = dst / "cases" / row["case_id"]
            for kind in ("state", "witness", "schema"):
                row[f"{kind}_sha256"] = fb.sha(case_dir / f"{kind}.json")
    fb.jsonl(dst / "cases88.jsonl", rows)
    old_lock = json.loads((dst / "data_lock.json").read_text(encoding="utf-8"))
    files = {str(p.relative_to(dst)).replace("\\", "/"): fb.sha(p) for p in sorted(dst.rglob("*")) if p.is_file() and p.name != "data_lock.json"}
    lock = dict(old_lock, variant="lodging_catalogue", source_data_lock_sha256=fb.sha(src / "data_lock.json"),
                lodging_catalogue=dict(file=catalogue.name, sha256=fb.sha(dst / catalogue.name)),
                builder_sha256=fb.sha(__file__), files=files)
    fb.dump(dst / "data_lock.json", lock)
    check = state_check(dst, dst / "lodging_state_check.json")
    out = dict(cells=report, all_witness_passed=all(r["passed"] for r in report), state_check=check["summary"],
               data_lock_sha256=fb.sha(dst / "data_lock.json"))
    fb.dump(dst / "catalogue_build_report.json", out)
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--src", type=Path, required=True)
    p.add_argument("--dst", type=Path, required=True)
    p.add_argument("--catalogue", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(build(a.src, a.dst, a.catalogue), ensure_ascii=False, default=str))
