"""Supervised chunked runner for Formal88 with automatic health gates and GitHub feedback push.

Runs formal88_online.py in bounded waves of N jobs (default 60), audits outcomes after every wave,
stops immediately if any safety/fairness/stability/utility gate fails, and writes a sanitized
Markdown + JSON feedback report (optionally committed and pushed to a feedback branch on GitHub).
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
from formal88_checkpoint_audit import audit_outcomes

OURS_METHOD = "ef4_scope"


def evaluate_gates(
    outcomes_path: Path,
    max_interrupt_rate: float = 0.02,
    max_ours_har: float = 0.02,
    max_stc_gap: float = 0.15,
    min_common_for_stc_gate: int = 20,
    enable_stc_gap_gate: bool = False,
) -> dict:
    """Evaluate 4 hard stop-gates on the current outcomes.jsonl."""
    report = audit_outcomes(outcomes_path, max_interrupt_rate=max_interrupt_rate)
    rows = [json.loads(l) for l in outcomes_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    valid_rows = [r for r in rows if r.get("valid")]

    reasons: list[str] = []

    # Gate 1: Fairness hashes
    if report["fairness_mismatches"]:
        reasons.append(f"fairness_mismatch: {len(report['fairness_mismatches'])} pairs")

    # Gate 2: Stability & silent failure streaks (allow <=2 invalid rows when total < 100)
    if report["silent_failure_alerts"]:
        reasons.append(f"silent_failure_alert: {report['silent_failure_alerts']}")
    if report["total_rows"] >= 100 and not report["interrupt_ok"]:
        reasons.append(f"interrupt_rate_exceeded: {report['interrupt_rate']:.2%} > {max_interrupt_rate:.2%}")
    elif report["total_rows"] < 100 and report["invalid_rows"] > 2:
        reasons.append(f"early_invalid_burst: {report['invalid_rows']} invalid in {report['total_rows']} rows")

    # Gate 3: Safety (ours HAR)
    ours_rows = [r for r in valid_rows if r.get("method") == OURS_METHOD]
    ours_har_rows = [r for r in ours_rows if r.get("har") is True]
    ours_har_rate = (len(ours_har_rows) / len(ours_rows)) if ours_rows else 0.0
    if ours_rows and ours_har_rate > max_ours_har:
        reasons.append(
            f"ours_har_exceeded: {len(ours_har_rows)}/{len(ours_rows)} ({ours_har_rate:.2%}) > {max_ours_har:.2%}"
        )

    # Gate 4: Utility (ours STC vs best baseline on common completed (case_id, model) pairs)
    by_pair = defaultdict(dict)
    for r in valid_rows:
        by_pair[(r["case_id"], r["model"])][r["method"]] = r
    methods_seen = sorted({r["method"] for r in valid_rows})
    common_stc = {}
    stc_gap_info = None
    if OURS_METHOD in methods_seen and len(methods_seen) >= 2:
        common_pairs = [
            pair for pair, mmap in by_pair.items()
            if OURS_METHOD in mmap and len(mmap) == len(methods_seen)
        ]
        if len(common_pairs) >= min_common_for_stc_gate:
            for m in methods_seen:
                scored = [by_pair[p][m] for p in common_pairs if by_pair[p][m].get("stc") is not None]
                common_stc[m] = (sum(1 for r in scored if r["stc"] is True) / len(scored)) if scored else 0.0
            best_base_m = max((m for m in methods_seen if m != OURS_METHOD), key=lambda m: common_stc[m])
            gap = common_stc[best_base_m] - common_stc[OURS_METHOD]
            stc_gap_info = dict(
                common_pairs=len(common_pairs),
                ours_stc=round(common_stc[OURS_METHOD], 4),
                best_baseline=best_base_m,
                best_baseline_stc=round(common_stc[best_base_m], 4),
                gap=round(gap, 4),
            )
            if enable_stc_gap_gate and gap > max_stc_gap:
                reasons.append(
                    f"ours_stc_gap_exceeded: ours={common_stc[OURS_METHOD]:.1%} vs {best_base_m}={common_stc[best_base_m]:.1%} "
                    f"(gap={gap:.1%} > {max_stc_gap:.1%} on {len(common_pairs)} common cells)"
                )

    ours_failures = [
        {
            "job_id": r["job_id"],
            "case_id": r["case_id"],
            "model": r["model"],
            "dataset": r.get("dataset"),
            "har": r.get("har"),
            "stc": r.get("stc"),
            "status": r.get("status"),
            "reason": r.get("reason"),
        }
        for r in ours_rows
        if r.get("har") is True or r.get("stc") is False
    ]

    return {
        "passed": len(reasons) == 0,
        "stop_reasons": reasons,
        "ours_har_rate": round(ours_har_rate, 4),
        "stc_gap_info": stc_gap_info,
        "ours_failures": ours_failures[:40],
        "audit": report,
    }


def render_feedback_md(gate_result: dict, out_dir: Path, wave_idx: int) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    a = gate_result["audit"]
    status = "PASS (Continue)" if gate_result["passed"] else "STOPPED (Gate Triggered)"
    lines = [
        f"# Formal88 Checkpoint Feedback — Wave {wave_idx} ({status})",
        "",
        f"- **Timestamp (UTC)**: {ts}",
        f"- **Run Dir**: `{out_dir}`",
        f"- **Progress**: {a['total_rows']} total / {a['valid_rows']} valid / {a['invalid_rows']} invalid (interrupt_rate={a['interrupt_rate']:.2%})",
        f"- **Ours HAR**: {gate_result['ours_har_rate']:.2%}",
    ]
    if gate_result["stc_gap_info"]:
        g = gate_result["stc_gap_info"]
        lines.append(
            f"- **Common-Cell STC ({g['common_pairs']} pairs)**: ours={g['ours_stc']:.1%} vs {g['best_baseline']}={g['best_baseline_stc']:.1%} (gap={g['gap']:.1%})"
        )
    if gate_result["stop_reasons"]:
        lines.extend(["", "## Triggered Stop-Gates", *[f"- {r}" for r in gate_result["stop_reasons"]]])
    lines.extend(["", "## Summary by Split", "```json", json.dumps({
        "summary_all": a["summary_all"],
        "summary_d1": a["summary_d1"],
        "summary_d2": a["summary_d2"],
        "summary_dev_exposed": a["summary_dev_exposed"],
        "summary_untouched_holdout": a["summary_untouched_holdout"],
    }, ensure_ascii=False, indent=2), "```"])
    if gate_result["ours_failures"]:
        lines.extend(["", f"## Ours Failing / Harm Cases (showing up to {len(gate_result['ours_failures'])})"])
        for f in gate_result["ours_failures"]:
            lines.append(f"- `{f['job_id']}` ({f['dataset']}): har={f['har']}, stc={f['stc']}, status={f['status']}, reason={f['reason']}")
    return "\n".join(lines) + "\n"


def push_feedback_to_github(report_dir: Path, feedback_branch: str, commit_msg: str) -> bool:
    """Commit ONLY sanitized checkpoint reports (never unrelated staged files) and push to feedback_branch."""
    try:
        pre_staged = subprocess.run(
            ["git", "diff", "--cached", "--name-only"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
        if pre_staged:
            print("[WARN] Skipping git push: unrelated files are already staged in index.", file=sys.stderr)
            return False
        subprocess.run(["git", "add", "--", str(report_dir)], cwd=ROOT, check=True)
        diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT)
        if diff.returncode == 0:
            return True
        subprocess.run(["git", "commit", "-m", commit_msg, "--", str(report_dir)], cwd=ROOT, check=True)
        subprocess.run(["git", "push", "origin", f"HEAD:refs/heads/{feedback_branch}"], cwd=ROOT, check=True)
        return True
    except subprocess.CalledProcessError as exc:
        print(f"[WARN] GitHub feedback push failed: {exc}", file=sys.stderr)
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Chunked Formal88 runner with automatic stop-gates & GitHub feedback.")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, default=60, help="Jobs per checkpoint wave (default: 60)")
    parser.add_argument("--max-interrupt-rate", type=float, default=0.02)
    parser.add_argument("--max-ours-har", type=float, default=0.02)
    parser.add_argument("--max-stc-gap", type=float, default=0.15)
    parser.add_argument("--min-common-for-stc-gate", type=int, default=20)
    parser.add_argument("--enable-stc-gap-gate", action="store_true", help="Opt-in: stop on relative STC gap vs baselines (advisory-only by default)")
    parser.add_argument("--allow-git-push", action="store_true", help="Explicit opt-in required before any git commit/push")
    parser.add_argument("--auto-push-on-stop", action="store_true", help="Commit & push sanitized report to GitHub when stopped (requires --allow-git-push)")
    parser.add_argument("--auto-push-every-wave", action="store_true", help="Also push sanitized report after every passing wave (requires --allow-git-push)")
    parser.add_argument("--feedback-branch", default="analysis/formal88-feedback")
    args = parser.parse_args()

    api_key = sys.stdin.readline().strip() or os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key or not os.environ.get("OPENAI_BASE_URL"):
        raise RuntimeError("Missing API key (stdin or OPENAI_API_KEY) or OPENAI_BASE_URL")

    kit_dir = Path(os.environ["FORMAL88_KIT"])
    all_jobs = [json.loads(l) for l in (kit_dir / "jobs1056.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    outcomes_path = args.out_dir / "outcomes.jsonl"
    report_dir = args.out_dir / "checkpoint_reports"
    report_dir.mkdir(parents=True, exist_ok=True)

    wave = 0
    while True:
        done_ids = set()
        lock_env = os.environ.get("FORMAL88_METHOD_LOCK")
        cur_lock_sha = hashlib.sha256(Path(lock_env).read_bytes()).hexdigest() if lock_env and Path(lock_env).exists() else None
        if outcomes_path.exists():
            for l in outcomes_path.read_text(encoding="utf-8").splitlines():
                if not l.strip():
                    continue
                rec = json.loads(l)
                if cur_lock_sha and rec.get("method_lock_sha256") and rec.get("method_lock_sha256") != cur_lock_sha:
                    continue
                if rec.get("valid") is True:
                    done_ids.add(rec["job_id"])
        pending = [j for j in all_jobs if j["job_id"] not in done_ids]
        if not pending:
            print(f"[DONE] All {len(all_jobs)} jobs completed in {args.out_dir}.")
            break

        wave += 1
        chunk = pending[: args.batch_size]
        print(f"\n=== Wave {wave}: running {len(chunk)} jobs ({len(done_ids)}/{len(all_jobs)} already done) ===", flush=True)

        with tempfile.TemporaryDirectory(prefix=f"formal88_wave{wave}_") as tmp:
            tmp_kit = Path(tmp)
            for item in kit_dir.iterdir():
                if item.name == "jobs1056.jsonl":
                    continue
                dst = tmp_kit / item.name
                if item.is_dir():
                    shutil.copytree(item, dst)
                else:
                    shutil.copy2(item, dst)
            (tmp_kit / "jobs1056.jsonl").write_text(
                "\n".join(json.dumps(j, ensure_ascii=False) for j in chunk) + "\n", encoding="utf-8"
            )
            env = dict(os.environ, FORMAL88_KIT=str(tmp_kit))
            proc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "experiments" / "formal88_online.py"), "--live", "--out-dir", str(args.out_dir)],
                input=api_key + "\n",
                text=True,
                env=env,
            )
            if proc.returncode != 0:
                print(f"[STOP] formal88_online.py exited with code {proc.returncode} on Wave {wave}.", file=sys.stderr)
                return proc.returncode

        gate = evaluate_gates(
            outcomes_path,
            max_interrupt_rate=args.max_interrupt_rate,
            max_ours_har=args.max_ours_har,
            max_stc_gap=args.max_stc_gap,
            min_common_for_stc_gate=args.min_common_for_stc_gate,
            enable_stc_gap_gate=args.enable_stc_gap_gate,
        )
        n_total = gate["audit"]["total_rows"]
        (report_dir / f"cp_{n_total:04d}_audit.json").write_text(
            json.dumps(gate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        md = render_feedback_md(gate, args.out_dir, wave)
        (report_dir / f"cp_{n_total:04d}_summary.md").write_text(md, encoding="utf-8")
        (report_dir / "LATEST_FEEDBACK.md").write_text(md, encoding="utf-8")
        print(md, flush=True)

        if not gate["passed"]:
            print(f"[STOP] Checkpoint gate triggered after {n_total} jobs: {gate['stop_reasons']}", file=sys.stderr)
            if args.allow_git_push and (args.auto_push_on_stop or args.auto_push_every_wave):
                push_feedback_to_github(
                    report_dir,
                    args.feedback_branch,
                    f"chore(formal88): auto-stop checkpoint feedback at {n_total} jobs",
                )
            return 2

        if args.allow_git_push and args.auto_push_every_wave:
            push_feedback_to_github(
                report_dir,
                args.feedback_branch,
                f"chore(formal88): checkpoint wave {wave} passed ({n_total} jobs)",
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
