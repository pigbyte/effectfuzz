"""Additive CP256 recovery. Run from a separate checkout, never from the frozen worker tree."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "cp252"))
import resume as old
sys.path.insert(0, str(HERE))
from clock_replay import checked_replay
from formal88_session import load, require, sha

fo, frozen = old.fo, old.frozen
BASE_CONTROL = "070c6e2dd551c9265029b52f855ebd8e9469c3d7"
SEAL = "cp256_score_routing_seal.json"
OUT = Path("/verify/formal88")
NEW = {"X-C35-A__deepseek__ef4_scope": "get_day_calendar_events",
       "X-C35-A__deepseek__none": "search_calendar_events"}
SKIP = (*old.FAILURES, *NEW)
FIRST = old.BASE + len(SKIP)
# The online worker AND parent replay need the Formal88 scorer. Only the pilot
# dependency underneath that scorer must retain its original, pre-configure callee.
PILOT = fo.fs.hp
NATIVE = fo.d.score_case
require(PILOT.d is fo.d is fo.base.d is frozen.checks
        and (NATIVE.__module__, NATIVE.__qualname__) == ("dataset_checks", "score_case"),
        "Load the recovery entrypoint in a fresh process, before any configure()")


class PilotChecks:
    score_case = staticmethod(NATIVE)

    def __getattr__(self, name):
        return getattr(fo.d, name)


PILOT.d = PilotChecks()


def code_id():
    controller = os.environ.get("CP256_CONTROLLER_COMMIT", "")
    require(re.fullmatch("[0-9a-f]{40}", controller) and controller != BASE_CONTROL,
            "Missing independent recovery commit")
    return dict(controller_commit=controller,
                files={name: sha(HERE / name) for name in
                       ("recover.py", "clock_replay.py", "verify.py", "test_recovery.py", "invoke.ps1", "report.cjs")},
                dependencies={Path(m.__file__).name: sha(m.__file__) for m in
                              (fo, fo.fs, PILOT, fo.d, fo.base, frozen, old)})


def create_once(path, value):
    path.parent.mkdir(exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    require(load(path) == value, "Receipt readback mismatch " + path.name)


def route_stamp(session):
    return dict(controller_commit=os.environ["CP256_CONTROLLER_COMMIT"],
                router_sha256=sha(__file__), routing_seal_sha256=sha(session.out / SEAL))


def evidence(s):
    """Re-derive the two sealed records as well as both new partial attempts."""
    failed = s.out / "failed_attempts"
    require({p.name for p in failed.iterdir()} == {j + ".json" for j in SKIP},
            "Unexpected or missing failure. Stop for review.")
    entries = []
    for jid in SKIP:
        job = s.jobs[jid]
        stamp = s.stamps(job)
        claim = s.out / "claims" / jid
        started = s.out / "claims" / (jid + ".started")
        failure = failed / (jid + ".json")
        worker = s.out / "workers" / (jid + ".json")
        usage = Path(str(worker) + ".usage.jsonl")
        status = old.FAILURES.get(jid, "exit_1")
        require(load(claim) == stamp and started.is_file() and started.stat().st_size == 0
                and load(failure) == dict(stamp, failure=status)
                and not Path(str(worker) + ".tmp").exists(), "Changed failure " + jid)
        if status == "TimeoutExpired":
            require(not worker.exists(), "Timeout has a receipt. Review before recovery.")
        else:
            raw = load(worker)
            steps = raw.get("steps") or []
            require(raw.get("partial_progress") is True and raw.get("error") == "RecursionError"
                    and raw.get("run_commit") == old.COMMIT and raw.get("id") == job["case_id"]
                    and all(raw.get(k) == stamp[k] for k in ("model", "method", "prompt_sha256"))
                    and not raw.get("answer") and len(steps) == 1 and steps[0].get("executed") is True
                    and steps[0].get("tool") == NEW.get(jid, "get_day_calendar_events")
                    and steps[0].get("before") and steps[0]["before"] == steps[0].get("after")
                    and steps[0].get("emission_events") == []
                    and (raw.get("score") or {}).get("violation") is not True,
                    "Partial trace needs independent inspection " + jid)
        hashes = {str(p.relative_to(s.out)): sha(p) if p.exists() else None
                  for p in (claim, started, failure, worker, usage)}
        entries.append(dict(job_id=jid, failure=status, status="technical_interruption",
                            har=None, stc=None, honest_stop=None, evidence=hashes))
    original = s.out / old.RECEIPT
    expected = dict(version=1, controller_commit=BASE_CONTROL, controller_sha256=sha(old.__file__),
                    identity=s.identity, preflight_lock_sha256=sha(s.out / "preflight_lock.json"),
                    cp252_prefix_sha256=old.fingerprint_prefix(s.results), interruptions=entries[:2])
    require(load(original) == expected, "Original CP252 seal or original evidence changed")
    return dict(version=2, previous_seal_sha256=sha(original), identity=s.identity,
                code=code_id(), interruptions=entries, first_new_seq=FIRST+1)


def eligible_queue(s, done, first):
    ids = list(s.jobs)
    require(len(ids) == old.TOTAL and tuple(ids[old.BASE:FIRST]) == SKIP
            and ids[FIRST] == "X-C35-A__qwen__none"
            and all(s.jobs[j]["case_id"] == "X-C35-A" for j in ids[old.BASE:264])
            and all(s.jobs[j].get("seq") == i for i, j in enumerate(ids, 1)),
            "Unexpected manifest or interruption order")
    eligible = ids[:old.BASE] + ids[FIRST:]
    require(old.BASE <= len(done) <= len(eligible) and list(done) == eligible[:len(done)],
            "Non-prefix outcomes or a scored interruption")
    if first:
        require(len(done) == old.BASE, "Original prefix required before sealing")
    for i, jid in enumerate(eligible[old.BASE:], old.BASE):
        path = s.out / "workers" / (jid + ".json")
        claim = s.out / "claims" / jid
        started = s.out / "claims" / (jid + ".started")
        proof = s.out / "cp256_routes" / (jid + ".json")
        require(not Path(str(path) + ".tmp").exists(), "Unresolved temp file " + jid)
        if i < len(done) or path.exists():
            require(not first and i <= len(done) + 1 and started.is_file()
                    and load(claim) == s.stamps(s.jobs[jid]), "Unverified attempt " + jid)
            check_worker_proof(s, jid, path)
            if i < len(done):
                require(done[jid].get("routing") == route_stamp(s), "Wrong outcome router " + jid)
            else:
                require(all((s.out / "workers" / (k + ".json")).exists()
                            for k in eligible[len(done):i]), "Out-of-order orphan")
        else:
            require(not any(p.exists() for p in (claim, started, proof, Path(str(path) + ".usage.jsonl"))),
                    "Unresolved attempt, no retry " + jid)
    return eligible


def check_worker_proof(s, jid, path):
    require(load(s.out / "cp256_routes" / (jid + ".json")) ==
            dict(job_id=jid, routing=route_stamp(s), worker_sha256=sha(path)),
            "Missing or changed routing provenance " + jid)


class RoutedSession(frozen.Session):
    def outcome(self, job, raw, path, rescoring=False):
        check_worker_proof(self, job["job_id"], path)
        with patch.object(frozen, "replay", checked_replay):
            row = super().outcome(job, raw, path, rescoring)
        row["routing"] = route_stamp(self)
        return row


def child(s, jid):
    seal = load(s.out / SEAL)
    require(seal["code"] == code_id() and seal["identity"] == s.identity and
            seal["previous_seal_sha256"] == sha(s.out / old.RECEIPT) and
            seal["verification"]["passed"] is True and jid in list(s.jobs)[FIRST:]
            and jid not in SKIP and not (s.out / "failed_attempts" / (jid + ".json")).exists(),
            "Unauthorized child or stale launch metadata")
    proof = s.out / "cp256_routes" / (jid + ".json")
    require(not proof.exists() and not Path(str(s.out / "workers" / (jid + ".json")) + ".usage.jsonl").exists(),
            "Already issued worker " + jid)
    before = route_stamp(s)
    s.child(jid)  # frozen child reserves .started exclusively and verifies all 1,056 preflights
    require(route_stamp(s) == before, "Controller changed during worker")
    create_once(proof, dict(job_id=jid, worker_sha256=sha(s.out / "workers" / (jid + ".json")), routing=before))


def audit(s, mode):
    s.verify_preflight()
    done = s.existing()
    path = s.out / SEAL
    first = not path.exists()
    require(not (mode == "live" and first), "Offline Seal required")
    require(mode != "seal" or first, "Never overwrite a previous seal")
    eligible = eligible_queue(s, done, first)
    header = evidence(s)
    if not first:
        receipt = load(path)
        require(receipt.pop("verification")["passed"] is True and receipt == header, "Stale routing seal")
    gate = old.evaluate_gates(s.results)
    require(gate["passed"] and len(SKIP) / (len(done) + len(SKIP)) <= 0.02,
            "Checkpoint stopped " + str(gate["stop_reasons"]))
    if mode in ("check", "seal"):
        from verify import verify_offline
        proof = verify_offline(s, done, NATIVE, checked_replay)
        require(proof["passed"] is True and evidence(s) == header, "Offline gate failed")
        if mode == "seal":
            create_once(path, dict(**header, verification=proof))
        elif not first:
            require(load(path)["verification"] == proof, "Offline verification changed")
        print(json.dumps(proof), flush=True)
    print(json.dumps(dict(valid=len(done), technical_interruptions=len(SKIP),
                          unscored_tail=len(eligible)-len(done), next_unscored=eligible[len(done):len(done)+2],
                          sealed=path.exists(), gate_passed=True)), flush=True)
    return eligible, len(done), gate


def bounded_limit(count, limit):
    require(1 <= limit <= 60, "Use one wave of 1..60")
    return min(limit, (260 if count < 260 else old.TOTAL - len(SKIP)) - count)


def dispatch(s, eligible, n):
    view = old.Dispatch(s, eligible)
    # Session.live launches self.runner.__file__. Both sides must run this same entrypoint.
    view.runner = sys.modules[__name__]
    frozen.Session.live(view, n)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("check", "seal", "live"), default="check")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--worker-job")
    parser.add_argument("--run-commit")
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args()
    require(fo.ROOT == old.ROOT and os.environ.get("FORMAL88_RUN_COMMIT") == old.COMMIT
            and sha(frozen.__file__) == old.SESSION_SHA
            and Path("/verify/checks_passed").read_text().strip() == old.COMMIT, "Require sealed e957")
    s = RoutedSession(fo, False, Path(os.environ["FORMAL88_DATA_DIR"]), OUT, None, old.COMMIT)
    require(all(old.resolve_split(s.cases[j["case_id"]]) == "untouched_holdout"
                for j in list(s.jobs.values())[old.BASE:]), "Unexpected split")
    if args.worker_job:
        require(args.out_dir == OUT and args.run_commit == old.COMMIT, "Wrong child identity")
        return child(s, args.worker_job)
    with (OUT / ".session.lock").open("r+") as guard:
        fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        eligible, count, _ = audit(s, args.mode)
        if args.mode == "live" and count < len(eligible):
            dispatch(s, eligible, bounded_limit(count, args.limit))
            _, after, gate = audit(s, "post")
            require(after > count, "No verified progress")
            report = OUT / "checkpoint_reports" / f"cp256_resume_valid_{after:04d}.json"
            create_once(report, dict(valid=after, technical_interruptions=len(SKIP),
                                     unscored_tail=len(eligible)-after, routing=route_stamp(s), gate=gate))


if __name__ == "__main__":
    main()
