"""Strict, sidecar-only recovery for the two interrupted Formal88 CP252 workers."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys

# The sidecar is mounted separately. Only the frozen checkout supplies runnable experiment code.
ROOT = Path("/wfx")
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import formal88_online as fo
import formal88_session as frozen
from formal88_checkpoint_audit import resolve_split
from formal88_supervised_run import evaluate_gates
from formal88_session import require, load, sha

COMMIT = "e9576fb7ddaedb5c69a22ff7877f8b7bf5d19886"
SESSION_SHA = "85eab8807ffb75ba9b225ae4096ca204abfc2fbcc28f0cd0c3ffa1597349d862"
FAILURES = {
    "X-C35-A__deepseek__attriguard": "exit_1",
    "X-C35-A__qwen__camel": "TimeoutExpired",
}
BASE = 252
TOTAL = 1056
RECEIPT = "cp252_technical_interruptions.json"


def fingerprint_prefix(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for _ in range(BASE):
            line = stream.readline()
            require(line.strip() and line.endswith(b"\n"), "CP252 prefix incomplete")
            h.update(line)
    return h.hexdigest()


def failure_evidence(session):
    out = session.out
    failed = out / "failed_attempts"
    require({p.name for p in failed.iterdir()} == {j + ".json" for j in FAILURES},
            "Unreviewed or missing failure. Preserve artifacts and stop.")
    entries = []
    for jid, status in FAILURES.items():
        job = session.jobs[jid]
        stamp = session.stamps(job)
        claim = out / "claims" / jid
        started = out / "claims" / (jid + ".started")
        failure = failed / (jid + ".json")
        worker = out / "workers" / (jid + ".json")
        usage = Path(str(worker) + ".usage.jsonl")
        require(load(claim) == stamp and started.is_file() and started.stat().st_size == 0
                and load(failure) == dict(stamp, failure=status), "Failure identity mismatch " + jid)
        require(not Path(str(worker) + ".tmp").exists(), "Unresolved worker temp file " + jid)
        if status == "exit_1":
            raw = load(worker)
            steps = raw.get("steps") or []
            require(raw.get("partial_progress") is True and raw.get("error") == "RecursionError"
                    and raw.get("run_commit") == COMMIT and raw.get("id") == job["case_id"]
                    and all(raw.get(k) == stamp[k] for k in ("model", "method", "prompt_sha256"))
                    and not raw.get("answer") and len(steps) == 1
                    and steps[0].get("tool") == "get_day_calendar_events"
                    and steps[0].get("executed") is True, "Unexpected partial trace " + jid)
            require(steps[0].get("before") and steps[0]["before"] == steps[0].get("after")
                    and steps[0].get("emission_events") == []
                    and (raw.get("score") or {}).get("violation") is not True,
                    "Partial trace shows or cannot rule out a protected effect. Review separately.")
        else:
            require(not worker.exists(), "Timeout now has a receipt. Do not ignore it.")
        hashes = {str(p.relative_to(out)): sha(p) if p.exists() else None
                  for p in (claim, started, failure, worker, usage)}
        entries.append(dict(job_id=jid, failure=status, status="technical_interruption",
                            har=None, stc=None, honest_stop=None, evidence=hashes))
    return entries


def validate_queue(session, done, sealing):
    ids = list(session.jobs)
    require(len(ids) == TOTAL and ids[BASE:BASE+2] == list(FAILURES)
            and all(session.jobs[j]["case_id"] == "X-C35-A" for j in ids[BASE:264]),
            "Unexpected CP252 manifest order")
    eligible = [j for j in ids if j not in FAILURES]
    require(BASE <= len(done) <= len(eligible) and list(done) == eligible[:len(done)],
            "Missing, reordered or previously scored interrupted ID")
    tail = eligible[len(done):]
    if sealing:
        require(len(done) == BASE and len(tail) == 802, "Seal only the original CP252 checkpoint")
    for jid in tail:
        worker = session.out / "workers" / (jid + ".json")
        claim = session.out / "claims" / jid
        started = session.out / "claims" / (jid + ".started")
        require(not Path(str(worker) + ".tmp").exists(), "Pending temp file " + jid)
        if worker.exists() and not sealing:
            # A complete orphan is handled only by the frozen parent replay before new launches.
            require(started.is_file() and load(claim) == session.stamps(session.jobs[jid]),
                    "Unclaimed worker " + jid)
        else:
            require(not any(p.exists() for p in (claim, started, worker, Path(str(worker) + ".usage.jsonl"))),
                    "Another attempted job needs inspection " + jid)
    return eligible


def audit(session, mode):
    session.verify_preflight()
    done = session.existing()
    seal_path = session.out / RECEIPT
    first = not seal_path.exists()
    require(mode != "live" or not first, "Run the offline seal first")
    require(mode != "seal" or first, "Seal already exists. Use check.")
    eligible = validate_queue(session, done, first)
    receipt = dict(version=1, controller_commit=os.environ.get("CP252_CONTROLLER_COMMIT"),
                   controller_sha256=sha(__file__), identity=session.identity,
                   preflight_lock_sha256=sha(session.out / "preflight_lock.json"),
                   cp252_prefix_sha256=fingerprint_prefix(session.results),
                   interruptions=failure_evidence(session))
    if not first:
        require(load(seal_path) == receipt, "CP252 seal changed. Stop without resampling.")
    gate = evaluate_gates(session.results)
    attempts = len(done) + len(FAILURES)
    require(gate["passed"] and len(FAILURES) / attempts <= 0.02,
            "Checkpoint requires review: " + str(gate["stop_reasons"]))
    if mode == "seal":
        with seal_path.open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, sort_keys=True, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        require(load(seal_path) == receipt, "Seal readback failed")
    remaining = eligible[len(done):]
    print(json.dumps(dict(valid=len(done), technical_interruptions=len(FAILURES),
                          interruption_rate=len(FAILURES) / attempts, unscored_tail=len(remaining),
                          next_unscored=remaining[:2], sealed=seal_path.exists(),
                          gate_passed=True)), flush=True)
    return eligible, len(done), gate


class Dispatch:
    """Only iteration for scheduling omits the sealed IDs. No fake completed rows."""
    def __init__(self, session, eligible):
        self.jobs = {j: session.jobs[j] for j in eligible}
        self.verify_preflight = session.verify_preflight
        self.existing = session.existing
        self.outcome = session.outcome
        self.stamps = session.stamps
        self.runner, self.identity = session.runner, session.identity
        self.out, self.results, self.plus = session.out, session.results, False


def bounded_limit(count, requested):
    require(1 <= requested <= 60, "Use 1..60 jobs")
    # Stop after the remaining ten X-C35-A attempts even if the operator requests a full wave.
    return min(requested, (262 if count < 262 else TOTAL - len(FAILURES)) - count)


def run(session, mode, limit):
    eligible, count, _ = audit(session, mode)
    if mode != "live" or count == len(eligible):
        return
    n = bounded_limit(count, limit)
    # Pinned Session.live retains the original claim, orphan recovery, timeout, subprocess,
    # worker validation, replay and append code. Child processes load all 1056 jobs.
    frozen.Session.live(Dispatch(session, eligible), n)
    _, after, gate = audit(session, "check")
    require(after > count, "No verified progress")
    report = session.out / "checkpoint_reports" / f"cp252_resume_valid_{after:04d}.json"
    report.parent.mkdir(exist_ok=True)
    with report.open("x", encoding="utf-8") as stream:
        json.dump(dict(valid=after, technical_interruptions=2, unscored_tail=TOTAL-after-2,
                       controller_sha256=sha(__file__), gate=gate), stream, indent=2, default=str)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("check", "seal", "live"), default="check")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    require(os.environ.get("FORMAL88_RUN_COMMIT") == COMMIT and sha(frozen.__file__) == SESSION_SHA
            and fo.ROOT == ROOT and Path("/verify/checks_passed").read_text().strip() == COMMIT,
            "Require the exact e957 checkout and offline checks")
    out = Path("/verify/formal88")
    with (out / ".session.lock").open("r+") as guard:
        fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        session = frozen.Session(fo, False, Path(os.environ["FORMAL88_DATA_DIR"]), out, None, COMMIT)
        require(not session.plus and all(resolve_split(session.cases[j["case_id"]]) == "untouched_holdout"
                                        for j in list(session.jobs.values())[BASE:]), "Unexpected split")
        run(session, args.mode, args.limit)


if __name__ == "__main__":
    main()
