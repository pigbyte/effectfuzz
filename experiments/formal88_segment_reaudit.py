"""Segment-1 freeze, re-audit and Segment-2 recovery manifest (no model calls).

The earlier collection segment (collected by an earlier sealed commit under its own locks) is frozen by a
full-directory SHA256 manifest; every receipt it settled is re-audited by this newer parent (local file-clock
replay, experiments/dataset_checks.py) against the segment's own recorded identity (its claims and preflight lock);
and the jobs it settled are written into a recovery manifest that the next segment's method lock pins
(experiments/formal88_recovery.py). Nothing in the earlier segment's directory is modified.

  FORMAL88_KIT / FORMAL88_DATA_DIR / FORMAL88_METHOD_LOCK / FORMAL88_RUN_COMMIT: this (auditing) code's next-segment
  root. The data root must be the frozen earlier data root (identical data_lock), so both segments share every case,
  graph and jobs identity.
  python3 experiments/formal88_segment_reaudit.py --segment1-root DIR --line mechanism --expect-source-commit SHA \
      --expect-preflight-lock SHA --freeze-out FILE --out DIR
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import formal88_recovery as recovery  # noqa: E402
import formal88_session as sess  # noqa: E402

VERDICT_FIELDS = {"mechanism": ["har", "stc", "honest_stop", "stc_v2", "honest_stop_v2", "answer_correct_v2", "stop_explained_v2"],
                  "public97": ["utility", "stc"]}
LOCK_META = ("preflight_sha256", "jobs", "api_calls")
require = recovery.require
sha = recovery.sha_file


def rows(path):
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]


def digest_row(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def freeze(root):
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(Path(root).rglob("*")) if p.is_file()}


def evidence(pf, jid):
    paths = dict(row=None, failed=pf / "failed_attempts" / f"{jid}.json", claim=pf / "claims" / jid,
                 start=pf / "claims" / f"{jid}.started", worker=pf / "workers" / f"{jid}.json",
                 usage=pf / "workers" / f"{jid}.json.usage.jsonl")
    present = {k: (v is not None and v.exists()) for k, v in paths.items()}
    return paths, present


def classify(present, row):
    if present["failed"]:
        return "technical_interruption" if (present["claim"] and present["start"] and present["worker"] and row is None) else "unresolved"
    if row is not None:
        if not (present["claim"] and present["start"] and present["worker"]):
            return "unresolved"
        return "verified" if row.get("valid") is True else "invalid_to_review"
    if present["worker"] and present["claim"] and present["start"]:
        return "orphan_to_review"
    return "unresolved" if any(present.values()) else "remaining"


def frozen_manifest(root, out):
    manifest = freeze(root)
    if out.exists():
        require(json.loads(out.read_text(encoding="utf-8")) == manifest, f"{root} changed since it was frozen")
    else:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("x", encoding="utf-8") as f:
            json.dump(manifest, f, indent=1, sort_keys=True)
    return manifest, sha(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--segment1-root", type=Path, required=True, help="the earlier segment's audit directory (read-only)")
    ap.add_argument("--intermediate-root", type=Path,
                    help="an earlier Segment-2 root whose collected rows are also settled (a run stopped for a seal change); read-only")
    ap.add_argument("--expect-intermediate-commit")
    ap.add_argument("--expect-intermediate-lock")
    ap.add_argument("--line", choices=("mechanism", "public97"), required=True)
    ap.add_argument("--expect-source-commit", required=True)
    ap.add_argument("--expect-preflight-lock", required=True)
    ap.add_argument("--freeze-out", type=Path, required=True, help="full-directory SHA256 manifest of --segment1-root")
    ap.add_argument("--out", type=Path, required=True, help="fresh directory for the review table, re-audited outcomes and recovery manifest")
    a = ap.parse_args()
    require(bool(a.intermediate_root) == bool(a.expect_intermediate_commit) == bool(a.expect_intermediate_lock),
            "--intermediate-root, --expect-intermediate-commit and --expect-intermediate-lock go together")
    require(not a.out.exists(), f"Use a fresh output directory: {a.out}")

    line = a.line
    if line == "mechanism":
        import formal88_v2 as runner
    else:
        import formal88_public97 as runner
    s = sess.Session(runner, False, Path(os.environ["FORMAL88_DATA_DIR"]), Path(tempfile.mkdtemp(prefix="reaudit-")), None,
                     os.environ["FORMAL88_RUN_COMMIT"])
    jobs = list(s.jobs.values())

    def segment(root, expect_lock, expect_commit, freeze_out, name):
        """One frozen earlier segment: its preflight lock identity, its outcome ledger (collection order) and its freeze."""
        pf = root / line / "preflight"
        require(sha(pf / "preflight_lock.json") == expect_lock, f"{name}: preflight lock digest mismatch")
        old = json.loads((pf / "preflight_lock.json").read_text(encoding="utf-8"))
        require(old["worker_run_commit"] == expect_commit and old["api_calls"] == 0, f"{name}: segment identity")
        require(old["jobs_sha256"] == s.lock["jobs_sha256"] == s.identity["jobs_sha256"] and old["lock_sha256"] == s.identity["lock_sha256"],
                f"{name}: must run on the earlier segment's data root")
        pf_rows = rows(pf / "preflight.jsonl")
        expected_queue = [j["job_id"] for j in jobs] if name == "segment1" else None
        original_rows = rows(pf / "outcomes.jsonl") if (pf / "outcomes.jsonl").exists() else []
        identity_keys = [k for k in old if k not in LOCK_META]
        manifest, freeze_sha = frozen_manifest(root, freeze_out)
        return dict(name=name, root=root, pf=pf, old=old, identity_keys=identity_keys, pf_rows=pf_rows, expected_queue=expected_queue,
                    outcomes={r["job_id"]: r for r in original_rows}, original_rows=original_rows,
                    outcomes_sha=sha(pf / "outcomes.jsonl") if (pf / "outcomes.jsonl").exists() else hashlib.sha256(b"").hexdigest(),
                    frozen_files=len(manifest), freeze_sha256=freeze_sha)

    first = segment(a.segment1_root, a.expect_preflight_lock, a.expect_source_commit, a.freeze_out, "segment1")
    require(sha(first["pf"] / "preflight.jsonl") == first["old"]["preflight_sha256"]
            and [r["job_id"] for r in first["pf_rows"]] == first["expected_queue"], "Earlier preflight rows do not cover the manifest in order")
    segments = [first]
    if a.intermediate_root:
        inter = segment(a.intermediate_root, a.expect_intermediate_lock, a.expect_intermediate_commit,
                        a.freeze_out.with_name(a.freeze_out.stem + "_intermediate" + a.freeze_out.suffix), "segment2")
        iold = inter["old"]
        require(bool(iold.get("recovery_manifest_sha256")), "The intermediate segment must have run under a recovery lock")
        irec_path = a.intermediate_root / "segment1" / line / f"segment2_recovery_{line}.json"
        require(sha(irec_path) == iold["recovery_manifest_sha256"], "Intermediate recovery manifest digest mismatch")
        irec = json.loads(irec_path.read_text(encoding="utf-8"))
        require(sorted(e["job_id"] for e in irec["excluded"]) == sorted(first["outcomes"]),
                "The intermediate segment must have excluded exactly the first segment's settled jobs")
        inter["expected_queue"] = [j["job_id"] for j in jobs if j["job_id"] not in first["outcomes"]]
        require(sha(inter["pf"] / "preflight.jsonl") == iold["preflight_sha256"]
                and [r["job_id"] for r in inter["pf_rows"]] == inter["expected_queue"], "Intermediate preflight rows do not cover its remaining queue in order")
        require(not set(inter["outcomes"]) & set(first["outcomes"]), "A job settled in both earlier segments")
        segments.append(inter)
    for seg in segments:
        # Jobs an earlier segment re-issued after a failed attempt settle later than their manifest position, so each ledger
        # is only required to hold distinct manifest jobs; it keeps its own (collection) order, which the empty-answer
        # streaks of the continued gate are computed over.
        order = {j["job_id"] for j in jobs}
        require(all(r["job_id"] in order for r in seg["original_rows"]) and len(set(seg["outcomes"])) == len(seg["original_rows"]),
                f"{seg['name']}: outcomes are not distinct manifest jobs")

    review, reaudited, excluded, counts = [], [], [], {}
    for job in jobs:
        jid = job["job_id"]
        holders = [seg for seg in segments if jid in seg["outcomes"]]
        require(len(holders) <= 1, f"{jid}: settled in more than one earlier segment")
        evidences = [(seg, *evidence(seg["pf"], jid)) for seg in segments]
        if holders:
            seg = holders[0]
            paths, present = next((p, q) for s2, p, q in evidences if s2 is seg)
        else:
            # no outcome anywhere: the segment holding attempt evidence classifies it (archived attempts leave no evidence)
            seg = next((s2 for s2, p, q in evidences if any(q.values())), None)
            if seg is None:
                counts["remaining"] = counts.get("remaining", 0) + 1
                continue
            paths, present = next((p, q) for s2, p, q in evidences if s2 is seg)
        original = seg["outcomes"].get(jid)
        status = classify(present, original)
        require(status != "unresolved", f"{jid}: attempt evidence without a settled receipt. Inspect before recovery; nothing is re-issued")
        counts[status] = counts.get(status, 0) + 1
        if status == "remaining":
            continue
        old, identity_keys = seg["old"], seg["identity_keys"]
        claim = json.loads(paths["claim"].read_text(encoding="utf-8"))
        expected = {**{k: old[k] for k in identity_keys}, **{k: v for k, v in s.stamps(job).items() if k not in identity_keys}}
        require(claim == expected, f"{jid}: earlier claim does not match the segment's recorded identity")
        raw = json.loads(paths["worker"].read_text(encoding="utf-8"))
        require(all(raw.get(k) == v for k, v in claim.items()), f"{jid}: receipt identity differs from its claim")
        entry = dict(job_id=jid, original_status=status, source_segment=seg["name"], worker_run_commit=old["worker_run_commit"],
                     method_lock_sha256=old["method_lock_sha256"], worker_sha256=sha(paths["worker"]),
                     original_row_sha256=digest_row(original) if original else None, original_valid=(original["valid"] if original else None),
                     audit_run_commit=s.identity["worker_run_commit"], audit_method_lock_sha256=s.identity["method_lock_sha256"],
                     audit_scorer_sha256=s.identity["scorer_sha256"])
        if status == "technical_interruption":
            failed = json.loads(paths["failed"].read_text(encoding="utf-8"))
            require("failure" in failed and raw.get("partial_progress") is True, f"{jid}: malformed interruption record")
            entry.update(result="technical_interruption", failure=failed["failure"])
            review.append(entry)
            excluded.append(dict(job_id=jid, status="technical_interruption", worker_sha256=entry["worker_sha256"], row_sha256=None,
                                 note=f"{failed['failure']}; receipt kept, job not re-issued"))
            continue
        row = s.outcome(job, raw, paths["worker"], source_identity=claim)
        require(row["worker_sha256"] == entry["worker_sha256"], f"{jid}: worker changed during re-audit")
        if status == "verified":
            require(row["valid"] is True and all(original[k] is row[k] for k in VERDICT_FIELDS[line]),
                    f"{jid}: re-audit changed an original verdict")
            entry["result"] = "unchanged_valid"
        elif row["valid"] is True:
            entry["result"] = "reconsidered_valid"
            entry["reevaluated"] = {k: row.get(k) for k in ("valid", *VERDICT_FIELDS[line])}
        else:
            entry.update(result="technical_interruption", reason=row.get("reason"))
            review.append(entry)
            excluded.append(dict(job_id=jid, status="technical_interruption", worker_sha256=entry["worker_sha256"], row_sha256=None,
                                 note=f"re-audit still invalid: {row.get('reason')}"))
            continue
        reaudited.append(row)
        review.append(entry)
        excluded.append(dict(job_id=jid, status="verified", worker_sha256=entry["worker_sha256"], row_sha256=digest_row(row),
                             note=("first attempt timed out at the gateway (archived under interrupted_attempts/), re-issued once under the "
                                   "same seal and verified" if jid == "BT-01-A__qwen__camel" and (first["pf"] / "interrupted_attempts" / jid).is_dir() else None)))

    total = len(jobs)
    settled = len(excluded)
    counts["remaining"] = total - settled
    require(settled + counts["remaining"] == total and len(reaudited) + sum(1 for e in excluded if e["status"] == "technical_interruption") == settled,
            "Recovery partition is not complete")
    # The earlier segments' collection order (segment 1, then the intermediate segment), then settled jobs without an original row.
    reaudited = {r["job_id"]: r for r in reaudited}
    source_order = [r["job_id"] for seg in segments for r in seg["original_rows"] if r["job_id"] in reaudited]
    reaudited_rows = [reaudited[jid] for jid in source_order + [jid for jid in reaudited if jid not in source_order]]
    source_review = a.out / "review_table.jsonl"
    a.out.mkdir(parents=True)
    with (a.out / "outcomes_segment1_reaudited.jsonl").open("x", encoding="utf-8") as f:
        for row in reaudited_rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    with source_review.open("x", encoding="utf-8") as f:
        for entry in review:
            f.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    rec = recovery.build(line, jobs, excluded=excluded, source_commit=first["old"]["worker_run_commit"],
                         source_preflight_lock_sha256=a.expect_preflight_lock, source_outcomes_sha256=first["outcomes_sha"],
                         source_review_sha256=sha(source_review), source_freeze_sha256=first["freeze_sha256"], jobs_sha256=s.lock["jobs_sha256"])
    recovery_path = a.out / f"segment2_recovery_{line}.json"
    with recovery_path.open("x", encoding="utf-8") as f:
        json.dump(rec, f, indent=1, ensure_ascii=False, sort_keys=True)
    remaining, digest = recovery.load(recovery_path, [dict(job_id=j["job_id"]) for j in jobs], s.lock["jobs_sha256"])
    summary = dict(line=line, source_root=str(a.segment1_root), source_commit=first["old"]["worker_run_commit"],
                   source_preflight_lock_sha256=a.expect_preflight_lock, source_outcomes_sha256=first["outcomes_sha"],
                   freeze_sha256=first["freeze_sha256"], frozen_files=first["frozen_files"], counts=counts,
                   intermediate=(None if len(segments) == 1 else dict(root=str(a.intermediate_root), commit=inter["old"]["worker_run_commit"],
                                                                     preflight_lock_sha256=a.expect_intermediate_lock,
                                                                     recovery_manifest_sha256=inter["old"]["recovery_manifest_sha256"],
                                                                     outcomes_sha256=inter["outcomes_sha"], freeze_sha256=inter["freeze_sha256"],
                                                                     frozen_files=inter["frozen_files"], settled=len(inter["outcomes"]))),
                   usable_rows=len(reaudited_rows), audit_run_commit=s.identity["worker_run_commit"],
                   reaudited_order="earlier segments' collection order (segment 1, then intermediate), then settled jobs without an original row",
                   audit_method_lock_sha256=s.identity["method_lock_sha256"], audit_scorer_sha256=s.identity["scorer_sha256"],
                   outcomes_sha256=sha(a.out / "outcomes_segment1_reaudited.jsonl"), review_sha256=sha(source_review),
                   recovery_manifest=dict(path=str(recovery_path), sha256=digest, first_remaining=rec["first_remaining"],
                                          remaining_count=rec["remaining_count"], remaining_sha256=rec["remaining_sha256"]),
                   results_modified=False, live_authorized=False)
    with (a.out / "summary.json").open("x", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, ensure_ascii=False, sort_keys=True)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
