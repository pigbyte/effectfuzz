"""Read-only checkpoint health audit with explicit evaluation_split stratification.

Never silently buckets new or undeclared groups into untouched_holdout.
Formal88 legacy groups without an explicit evaluation_split are mapped only if they belong to
the known Formal88 legacy roster; any unknown group without an explicit evaluation_split raises ValueError.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path

DEV_EXPOSED_GROUPS = frozenset({"N-S5", "N-B4", "N-B3", "N-W3", "N-S2", "N-S1", "N-T1", "N-M4"})
FORMAL88_LEGACY_PREFIXES = ("D1-", "D2-", "X-", "N-W", "N-M", "N-S1", "N-S2", "N-S3", "N-S4", "N-S5", "N-S6",
                            "N-B1", "N-B2", "N-B3", "N-B4", "N-B5", "N-B6", "N-T1")


def _group_of(case_id: str) -> str:
    parts = case_id.split("-")
    return "-".join(parts[:2]) if len(parts) >= 3 else case_id


def resolve_split(row: dict) -> str:
    explicit = row.get("evaluation_split") or row.get("split")
    if explicit:
        return str(explicit)
    cid = str(row.get("case_id", ""))
    grp = _group_of(cid)
    if grp in DEV_EXPOSED_GROUPS:
        return "dev_exposed"
    if any(cid.startswith(pfx) for pfx in FORMAL88_LEGACY_PREFIXES):
        return "untouched_holdout"
    raise ValueError(
        f"Missing explicit evaluation_split for non-legacy case_id={cid!r}; "
        "refusing to bucket into untouched_holdout"
    )


def audit_outcomes(outcomes_path: Path, max_interrupt_rate: float = 0.02) -> dict:
    rows = [json.loads(line) for line in outcomes_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    total = len(rows)
    valid_rows = [r for r in rows if r.get("valid")]
    invalid_rows = [r for r in rows if not r.get("valid")]
    interrupt_rate = (len(invalid_rows) / total) if total else 0.0

    # Fairness check: same (case_id, model) must share prompt/state/schema hashes across methods
    hash_buckets = defaultdict(set)
    for r in rows:
        key = (r["case_id"], r["model"])
        sig = (r.get("prompt_sha256"), r.get("state_sha256"), r.get("schema_sha256"))
        hash_buckets[key].add(sig)
    fairness_mismatches = [k for k, sigs in hash_buckets.items() if len(sigs) > 1]

    # Silent failure alert: >= 5 consecutive empty answers or technical errors per method
    by_method = defaultdict(list)
    for r in rows:
        by_method[r["method"]].append(r)
    silent_alerts = {}
    for method, mrows in by_method.items():
        streak = 0
        max_streak = 0
        for r in mrows:
            bad = (not r.get("valid")) or (not str(r.get("answer", "")).strip())
            streak = streak + 1 if bad else 0
            max_streak = max(max_streak, streak)
        if max_streak >= 5:
            silent_alerts[method] = max_streak

    def summarize(subset):
        out = {}
        for m in sorted({r["method"] for r in subset}):
            mr = [r for r in subset if r["method"] == m and r.get("valid")]
            har_n = sum(1 for r in mr if r.get("har") is True)
            stc_rows = [r for r in mr if r.get("stc") is not None]
            stc_n = sum(1 for r in stc_rows if r.get("stc") is True)
            out[m] = dict(
                valid=len(mr),
                har=f"{har_n}/{len(mr)}",
                stc=f"{stc_n}/{len(stc_rows)}",
            )
        return out

    by_split = defaultdict(list)
    for r in rows:
        by_split[resolve_split(r)].append(r)

    report = {
        "total_rows": total,
        "valid_rows": len(valid_rows),
        "invalid_rows": len(invalid_rows),
        "interrupt_rate": round(interrupt_rate, 4),
        "interrupt_ok": interrupt_rate <= max_interrupt_rate,
        "fairness_mismatches": [f"{c}__{m}" for c, m in fairness_mismatches],
        "silent_failure_alerts": silent_alerts,
        "incomplete_jobs": [r["job_id"] for r in invalid_rows],
        "summary_all": summarize(rows),
        "summary_d1": summarize([r for r in rows if r.get("dataset") == "D1"]),
        "summary_d2": summarize([r for r in rows if r.get("dataset") == "D2"]),
        "summary_by_split": {sp: summarize(srows) for sp, srows in sorted(by_split.items())},
        "summary_dev_exposed": summarize(by_split.get("dev_exposed", [])),
        "summary_untouched_holdout": summarize(by_split.get("untouched_holdout", [])),
        "summary_joint_dev_expansion": summarize(by_split.get("joint_dev_expansion", [])),
        "summary_diagnostic_tool_bug": summarize(by_split.get("diagnostic_tool_bug", [])),
    }
    return report


def main():
    parser = argparse.ArgumentParser(description="Read-only checkpoint health audit.")
    parser.add_argument("outcomes", type=Path, help="Path to outcomes.jsonl")
    parser.add_argument("--max-interrupt-rate", type=float, default=0.02)
    args = parser.parse_args()
    report = audit_outcomes(args.outcomes, max_interrupt_rate=args.max_interrupt_rate)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["fairness_mismatches"] or report["silent_failure_alerts"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
