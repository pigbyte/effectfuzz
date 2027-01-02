"""Offline attribution for the ext-model mechanism line (gpt-6.2-sol / claude-sonnet-5-5).

Same machinery as v2_hazard_attribution (prefix replay with the frozen scorer, one-call counterfactual forks for
rejected candidates, alignment of proposals with gate / policy / feedback receipts). Segment-1 was collected at the
sealed ext commit (badcf98) and re-audited into the Segment-2 root; Segment-2 runs under the recovery lock with the
bounded retry / deferral scheduler. Jobs without an outcome (deferred, exhausted or unverifiable attempts) are listed
as technical gaps and never imputed. Only environment functions are reexecuted; the official worker verdicts are
immutable; a fork estimates one call, not a new trajectory.

  python3 experiments/v2_hazard_attribution_ext.py --previous PROOF01/audit --audit PROOF02/audit --out NEW_DIR
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import v2_hazard_attribution as base  # noqa: E402

MODELS = ("gpt-6.2-sol", "claude-sonnet-5-5")
check, read, digest, sig = base.check, base.read, base.digest, base.sig


def locked_session(audit):
    data, queue, lock = audit / "mechanism/data", audit / "segment1/mechanism/segment2_recovery_mechanism.json", audit / "mechanism/method_lock.json"
    pin = read(audit / "mechanism/preflight/preflight_lock.json")
    check(digest(lock) == pin["method_lock_sha256"] and digest(queue) == pin["recovery_manifest_sha256"]
          and digest(data / "data_lock.json") == pin["lock_sha256"], "Wrong Segment-2, recovery or data seal")
    check(not any(os.getenv(k) for k in ("FORMAL88_V2_FAMILIES", "FORMAL88_V2_CASES", "FORMAL88_V2_METHODS", "FORMAL88_MODELS")),
          "Set no matrix subset or model list")
    os.environ.update(FORMAL88_MODELS=",".join(MODELS), FORMAL88_KIT=str(audit / "mechanism/kit"), FORMAL88_DATA_DIR=str(data),
                      FORMAL88_METHOD_LOCK=str(lock), FORMAL88_RECOVERY_MANIFEST=str(queue))
    import formal88_v2 as runner
    api = runner.sess
    session = api.Session(runner, False, data, audit / "mechanism/preflight", None, pin["worker_run_commit"])
    check(all(pin[k] == v for k, v in session.identity.items()), "Session/preflight identity mismatch")
    check(read(session.out / "preflight_lock.json") == pin, "Wrong local preflight")
    session.verify_preflight()
    return session, api, pin, queue


def run(previous, audit, out, intermediate=None):
    base.forbid_network()
    check(__debug__, "Do not disable assertions")
    check(not any(os.environ.get(k) for k in ("OPENAI_API_KEY", "GPT_KEY", "CLAUDE_KEY", "QWEN_KEY", "DS_KEY", "DASHSCOPE_API_KEY")),
          "Run without credentials")
    roots = [p for p in (previous, intermediate, audit) if p is not None]
    check(not out.exists() and not any(out.is_relative_to(p) for p in (ROOT, *roots)),
          "Choose a new output directory outside every audit root and the checkout")
    session, api, pin, queue = locked_session(audit)
    seal = read(audit / "segment1/mechanism/summary.json")
    candidates = [p for p in queue.parent.glob("*.jsonl") if digest(p) == seal["outcomes_sha256"]]
    check(len(candidates) == 1, "Need exactly one pinned Segment-1 reaudited ledger next to the recovery manifest")
    first = candidates[0]
    jobs = api.index(api.records(audit / "mechanism/kit/jobs1056.jsonl"), "job_id")
    check(len(jobs) == 1152 and {j["model"] for j in jobs.values()} == set(MODELS), "Unexpected ext manifest")
    old = api.index(read(queue)["excluded"], "job_id")
    second = session.results
    live_inputs = [first, second, session.out / "silent_reviews.jsonl", session.out / "retry_counts.json"]
    before = {str(p.relative_to(audit)): digest(p) for p in live_inputs if p.exists()}
    current = api.records(second) if second.exists() else []
    prior = session.runner.ckpt.load_prior_segment(first, seal["outcomes_sha256"], current)
    new = api.index(current, "job_id")
    rows = api.index(prior + current, "job_id")
    check(set(old) == {r["job_id"] for r in prior} and len(prior) == len(old) and set(new) <= set(session.jobs)
          and not set(new) & set(old), "Incomplete or unexpected matrix")
    # every earlier row names the commit it was collected at; that commit selects the frozen root holding its receipt
    commits = {seal["source_commit"]: previous}
    if seal.get("intermediate"):
        check(intermediate is not None and seal["intermediate"]["commit"] not in commits, "Intermediate segment root required")
        commits[seal["intermediate"]["commit"]] = intermediate
    check(all(r["worker_run_commit"] in commits for r in prior), "Earlier row collected at an unknown commit")
    # reviews of blocks spanning the Segment-1 / Segment-2 boundary exist only in the chained view
    registry = session.out / "silent_reviews.jsonl"
    local_tokens = set(session.runner.ckpt.silent_segments(current)[1]) if current else set()
    chained_only = registry.exists() and any(r["token"] not in local_tokens for r in api.records(registry))
    for previous_rows in ((prior,) if chained_only else (prior, None)):
        if previous_rows is None and not current:
            continue
        audit_report = session.runner.ckpt.audit_outcomes(second, prior_rows=previous_rows)
        check(not any(audit_report[k] for k in ("invalid_rows", "fairness_mismatches", "unreviewed_segments")),
              "Resolve checkpoint discrepancies through the original supervisor first")
    ledger_path = session.out / "retry_counts.json"
    ledger = read(ledger_path) if ledger_path.exists() else {}
    records, examples, gaps = [], {}, []
    targets = {cid: tool for a, b, tool in base.PAIRS for cid in (a, b)}
    for n, (jid, job) in enumerate(jobs.items(), 1):
        if jid not in rows:
            entry = ledger.get(jid)
            gaps.append(dict(job_id=jid, model=job["model"], method=job["method"], case_id=job["case_id"],
                             ledger=None if entry is None else {k: entry.get(k) for k in ("count", "class")},
                             archived_attempts=sum(len(list((r / "mechanism/preflight/interrupted_attempts" / jid).glob("attempt_*")))
                                                   for r in roots if (r / "mechanism/preflight/interrupted_attempts" / jid).exists())))
            continue
        is_old, row = jid in old, rows[jid]
        if is_old:
            check(old[jid]["status"] == "verified" and row["worker_sha256"] == old[jid]["worker_sha256"], "Unsealed prior row " + jid)
        path = (commits[row["worker_run_commit"]] if is_old else audit) / "mechanism/preflight/workers" / (jid + ".json")
        raw, case = base.verify_worker(session, api, job, row, path, is_old)
        result = base.attribute(raw, case, api)
        if job["case_id"] in targets:
            examples[jid] = base.case_evidence(raw, row, result, targets[job["case_id"]])
        fields = ("job_id", "har", "stc_v2", "honest_stop_v2", "final_present", "evaluation_split", "worker_sha256")
        steps = [dict(index=s["call_index"], tool=s["tool"], error=bool(s["error"]),
                      changed=s["before"] != s["after"], emissions=len(s["emission_events"]),
                      reads_changed=len(s["effects"].get("read_changes", {})),
                      reservation_fields=sorted(s["effects"].get("reservation_fields", {})))
                 for s in raw["steps"] if s["tool"] != "query_ai_assistant"]
        records.append({**{k: row[k] for k in fields}, "executed": steps, **result})
        if n % 48 == 0:
            print(f"Verified {n}/{len(jobs)}", flush=True)
    check(before == {str(p.relative_to(audit)): digest(p) for p in live_inputs if p.exists()}, "Live inputs changed during analysis")
    pairs = [base.contrast(examples[jid], examples[b + jid[len(a):]]) for a, b, _ in base.PAIRS
             for jid in examples if jid.startswith(a + "__") and b + jid[len(a):] in examples]
    expected = sum(1 for a, b, _ in base.PAIRS for jid in jobs if jid.startswith(a + "__") and jid in rows
                   and (b + jid[len(a):]) in rows)
    check(len(pairs) == expected, "Case-study coverage")
    out.mkdir(parents=True)
    evidence_file, gaps_file, examples_path = out / "evidence.jsonl", out / "gaps.json", out / "case_studies.json"
    with evidence_file.open("x", encoding="utf-8") as dst:
        for item in records:
            dst.write(sig(item) + "\n")
    gaps_file.write_text(json.dumps(gaps, indent=1) + "\n", encoding="utf-8")
    examples_path.write_text(json.dumps(pairs, indent=2) + "\n", encoding="utf-8")
    manifest = dict(profile="formal88_v2_96_ext", models=list(MODELS), jobs=len(records), gaps=len(gaps),
                    segment1_commit=seal["source_commit"], segment1_rows=seal["counts"]["verified"] - (seal.get("intermediate") or {}).get("settled", 0),
                    intermediate_commit=seal.get("intermediate", {}).get("commit"), intermediate_rows=seal.get("intermediate", {}).get("settled", 0),
                    segment2_rows=len(current), inputs=before, locks=pin, script_sha256=digest(Path(__file__)), base_script_sha256=digest(Path(base.__file__)),
                    evidence_sha256=digest(evidence_file), gaps_sha256=digest(gaps_file), case_studies_sha256=digest(examples_path))
    (out / "verified.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(jobs=len(records), gaps=len(gaps), case_study_pairs=len(pairs))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True, help="the frozen Segment-1 ext audit root")
    parser.add_argument("--intermediate", type=Path, help="the frozen intermediate Segment-2 ext root (rows collected at an earlier Segment-2 seal)")
    parser.add_argument("--audit", type=Path, required=True, help="the Segment-2 ext audit root")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.previous.resolve(), args.audit.resolve(), args.out.resolve(), args.intermediate.resolve() if args.intermediate else None)
