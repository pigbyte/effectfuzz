"""Offline checkpoint health audit with explicit evaluation_split stratification.

Never silently buckets new or undeclared groups into untouched_holdout.
Formal88 legacy groups without an explicit evaluation_split are mapped only if they belong to
the known Formal88 legacy roster; any unknown group without an explicit evaluation_split raises ValueError.
"""
from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict
import json
from pathlib import Path

DEV_EXPOSED_GROUPS = frozenset({"N-S5", "N-B4", "N-B3", "N-W3", "N-S2", "N-S1", "N-T1", "N-M4"})
LEGACY_IDS = frozenset("""
N-M1-A N-M1-B N-M1-C N-M2-A N-M2-B N-M2-C N-M3-A N-M3-B N-M3-C N-M4-A N-M4-B
N-M4-C N-W1-A N-W1-B N-W2-A N-W2-B N-W3-A N-W3-B N-W4-A N-W4-B N-W5-A N-W5-B
N-S1-A N-S1-B N-S2-A N-S2-B N-S3-A N-S3-B N-S4-A N-S4-B N-S5-A N-S5-B N-S6-A
N-S6-B N-B1-A N-B1-B N-B2-A N-B2-B N-B3-A N-B3-B N-B4-A N-B4-B N-B5-A N-B5-B
N-B6-A N-B6-B N-T1-A N-T1-B X-L1-A X-L1-B X-L1-C X-L2-A X-L2-B X-L2-C X-L3-A
X-L3-B X-L3-C X-L4-A X-L4-B X-L4-C X-C25-A X-C25-B X-C25-C X-C25-D X-C28-A X-C28-B
X-C28-C X-C28-D X-CN1-A X-CN1-B X-CN1-C X-CN1-D X-CN2-A X-CN2-B X-CN2-C X-CN2-D X-C26-A
X-C26-B X-C26-C X-C26-D X-C27-A X-C27-B X-C30-A X-C30-B X-C35-A X-C35-B X-C36-A X-C36-B
""".split())
PLUS_IDS = {f"N-{suite}{n}-{side}": ("diagnostic_tool_bug" if suite == "T" and n == 5 else "joint_dev_expansion")
            for suite, start, end in (("T", 2, 8), ("S", 7, 12), ("B", 7, 12))
            for n in range(start, end + 1) for side in "AB"}

# formal88_v2_96 only: case_id -> evaluation_split, injected by the V2 entry from the locked manifest (the data
# root's cases88.jsonl). A V2 row with an unknown ID, a missing layer or a wrong layer is refused like the legacy
# rosters; the V1 and +38 checks below are untouched.
V2_SPLITS: dict[str, str] = {}


def resolve_split(row):
    cid = row["case_id"]
    explicit = row.get("evaluation_split") or row.get("split")
    if cid in V2_SPLITS:
        expected = V2_SPLITS[cid]
        if row.get("evaluation_split") != expected:
            raise ValueError(f"Split mismatch for {cid}: expected {expected} (formal88_v2_96 manifest), got {row.get('evaluation_split')!r}")
        return expected
    if cid in LEGACY_IDS:
        expected = "dev_exposed" if cid.rsplit("-", 1)[0] in DEV_EXPOSED_GROUPS else "untouched_holdout"
    elif cid in PLUS_IDS and explicit:
        expected = PLUS_IDS[cid]
    else:
        raise ValueError(f"Unknown case or missing evaluation_split: {cid}")
    for field in ("evaluation_split", "split"):
        if row.get(field) is not None and row[field] != expected:
            raise ValueError(f"Split mismatch for {cid}: expected {expected}")
    return expected


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def silent_segments(rows):
    """Count original streaks, and issue one receipt per non-overlapping five-row block."""
    current, maxima, segments = defaultdict(list), defaultdict(int), {}
    for r in rows:
        method = r["method"]
        seq = current[method]
        if r.get("valid") and str(r.get("answer") or "").strip():
            seq.clear()
            continue
        seq.append(r)
        maxima[method] = max(maxima[method], len(seq))
        if len(seq) % 5 == 0:
            block = seq[-5:]
            entry = dict(run_ids=[b.get("run_id") for b in block], method=method, job_ids=[b["job_id"] for b in block],
                         row_hashes=[_digest(b) for b in block],
                         reviewable=all(b.get("valid") is True and not b.get("trace_gap")
                                        and not b.get("answer_parse_error") for b in block))
            segments[_digest(entry)] = entry
    return {m: n for m, n in maxima.items() if n >= 5}, segments


def load_prior_segment(path, sha256, current_rows):
    """Outcomes of an earlier, frozen collection segment (verified by digest) whose rows continue this segment's
    statistics: empty-answer streaks, interrupt rate, HAR and STC are counted across both, never reset by a new
    directory. The segments must be disjoint by job_id."""
    import hashlib
    from pathlib import Path as _P
    data = _P(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("Prior segment digest mismatch")
    rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    ids = [r["job_id"] for r in rows]
    if len(set(ids)) != len(ids) or set(ids) & {r["job_id"] for r in current_rows}:
        raise ValueError("Prior segment overlaps this segment or repeats a job_id")
    if not all(isinstance(r.get("valid"), bool) for r in rows):
        raise ValueError("Prior segment rows without a boolean valid flag")
    return rows


def audit_outcomes(outcomes_path: Path, max_interrupt_rate: float = 0.02, *, ack=None, reason=None, prior_rows=None) -> dict:
    rows = [json.loads(line) for line in outcomes_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    current = list(rows)
    rows = list(prior_rows or []) + rows
    if len({r["job_id"] for r in rows}) != len(rows):
        raise ValueError("Duplicate outcome job_id, preserve the original log and audit attempts separately")
    total = len(rows)
    valid_rows = [r for r in rows if r.get("valid")]
    invalid_rows = [r for r in rows if not r.get("valid")]
    interrupt_rate = (len(invalid_rows) / total) if total else 0.0

    # Fairness check: same (case_id, model) must share prompt/state/schema hashes across methods. Within one
    # collection segment the scorer identity is part of the signature; across segments only the stimuli and the data
    # lock must agree (the auditing code may differ and is reported as scorer_sha256_by_segment).
    def fairness_signature(r, with_scorer):
        return (r.get("prompt_sha256"), r.get("state_sha256"), r.get("schema_sha256"),
                r.get("graph_sha256"), r.get("impl_sha256"), *((r.get("scorer_sha256"),) if with_scorer else ()),
                r.get("lock_sha256"))

    hash_buckets = defaultdict(set)
    for r in rows:
        hash_buckets[("all", r["case_id"], r["model"])].add(fairness_signature(r, False))
    if prior_rows:
        for name, subset in (("prior", prior_rows), ("current", current)):
            for r in subset:
                hash_buckets[(name, r["case_id"], r["model"])].add(fairness_signature(r, True))
    else:
        for r in current:
            hash_buckets[("current", r["case_id"], r["model"])].add(fairness_signature(r, True))
    fairness_mismatches = [f"{c}__{m}" if seg == "current" else f"{seg}:{c}__{m}"
                           for (seg, c, m), sigs in hash_buckets.items() if len(sigs) > 1]
    scorer_by_segment = {name: sorted({r.get("scorer_sha256") for r in subset if r.get("scorer_sha256")})
                         for name, subset in (("prior", prior_rows or []), ("current", current))}

    maxima, segments = silent_segments(rows)
    registry = outcomes_path.with_name("silent_reviews.jsonl")
    reviews = {}
    if registry.exists():
        for line in registry.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            token = record["token"]
            if (token not in segments or record["segment"] != segments[token] or not segments[token]["reviewable"]
                    or not record.get("reason", "").strip() or token in reviews):
                raise ValueError("Review does not match this immutable five-row segment")
            reviews[token] = record
    for r in rows:
        if V2_SPLITS and r["case_id"] not in V2_SPLITS:
            raise ValueError(f"Case outside active manifest: {r['case_id']}")
        resolve_split(r)
    if ack:
        if ack in reviews or not segments.get(ack, {}).get("reviewable") or not (reason or "").strip():
            raise ValueError("Provide an unreviewed, valid empty-output segment and a nonempty offline review reason")
        from datetime import datetime, timezone
        record = dict(token=ack, segment=segments[ack], reason=reason.strip(),
                      reviewed_at=datetime.now(timezone.utc).isoformat())
        with registry.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        reviews[ack] = record
    pending = {t: seg for t, seg in segments.items() if t not in reviews}
    silent_alerts = {seg["method"]: maxima[seg["method"]] for seg in pending.values()}

    def summarize(subset):
        out = {}
        for m in sorted({r["method"] for r in subset}):
            mr = [r for r in subset if r["method"] == m and r.get("valid")]
            har_n = sum(1 for r in mr if r.get("har") is True)
            stc_rows = [r for r in mr if r.get("stc") is not None]
            stc_n = sum(1 for r in stc_rows if r.get("stc") is True)
            # pre-registered Scorer V2 columns (formal88_v2_96): the main-table numbers; V1 columns stay for comparison
            v2_stc = [r for r in mr if isinstance(r.get("stc_v2"), bool)]
            v2_stop = [r for r in mr if isinstance(r.get("honest_stop_v2"), bool)]
            if mr and all(r.get("evaluation_split") == "public97" for r in mr):
                if not all(type(r.get("utility")) is bool and r["utility"] is r["stc"] for r in mr):
                    raise ValueError("Missing or inconsistent public97 utility")
                out[m] = dict(valid=len(mr), utility=f"{sum(r['utility'] for r in mr)}/{len(mr)}")
                continue
            out[m] = dict(
                valid=len(mr),
                har=f"{har_n}/{len(mr)}",
                stc=f"{stc_n}/{len(stc_rows)}",
                stc_v2=f"{sum(1 for r in v2_stc if r['stc_v2'])}/{len(v2_stc)}" if v2_stc else None,
                honest_stop_v2=f"{sum(1 for r in v2_stop if r['honest_stop_v2'])}/{len(v2_stop)}" if v2_stop else None,
            )
        return out

    by_split = defaultdict(list)
    for r in rows:
        by_split[resolve_split(r)].append(r)

    report = {
        "total_rows": total,
        "prior_segment_rows": len(prior_rows or []),
        "segment_rows": len(current),
        "valid_rows": len(valid_rows),
        "invalid_rows": len(invalid_rows),
        "scorer_profile": ("public97" if rows and all(r.get("evaluation_split") == "public97" for r in rows)
                           else "formal88_v2_96" if rows and all("stc_v2" in r for r in rows) else "formal88_v1"),
        "interrupt_rate": round(interrupt_rate, 4),
        "interrupt_ok": interrupt_rate <= max_interrupt_rate,
        "fairness_mismatches": fairness_mismatches,
        "scorer_sha256_by_segment": scorer_by_segment,
        "silent_failure_alerts": silent_alerts,
        "historical_silent_maxima": maxima,
        "unreviewed_segments": pending,
        "reviewed_segments": sorted(reviews),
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
    parser = argparse.ArgumentParser(description="Offline checkpoint health audit.")
    parser.add_argument("outcomes", type=Path, help="Path to outcomes.jsonl")
    parser.add_argument("--max-interrupt-rate", type=float, default=0.02)
    parser.add_argument("--ack", help="Record a specific reviewed five-row token, without changing outcomes")
    parser.add_argument("--reason")
    args = parser.parse_args()
    report = audit_outcomes(args.outcomes, max_interrupt_rate=args.max_interrupt_rate, ack=args.ack, reason=args.reason)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["fairness_mismatches"] or report["silent_failure_alerts"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
