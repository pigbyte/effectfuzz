"""Segment-2 recovery: the remaining jobs of a sealed manifest after an earlier collection segment.

A recovery manifest lists, per line, the jobs of the sealed manifest that the earlier segment already settled
(verified receipts, or technical interruptions kept as such) and pins the exact remaining queue. The parent refuses
a manifest that does not match the kit's jobs file hash, the method lock's pinned manifest digest, or its own
remaining-queue digest, so no job is ever re-issued or skipped by an unsealed exclusion list.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

STATUSES = ("verified", "technical_interruption")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def remaining_queue(jobs, excluded):
    """Manifest order minus the excluded ids; every excluded id must exist exactly once in the manifest."""
    ids = [job["job_id"] for job in jobs]
    require(len(set(ids)) == len(ids), "duplicate job in manifest")
    require(len(excluded) == len(set(excluded)) and set(excluded) <= set(ids), "recovery exclusion outside the manifest")
    return [jid for jid in ids if jid not in set(excluded)]


def build(line, jobs, *, excluded, source_commit, source_preflight_lock_sha256, source_outcomes_sha256,
          source_review_sha256, source_freeze_sha256, jobs_sha256):
    """excluded: [{job_id, status, worker_sha256, row_sha256|None, note?}] in manifest order."""
    queue = remaining_queue(jobs, [e["job_id"] for e in excluded])
    counts = {s: sum(1 for e in excluded if e["status"] == s) for s in STATUSES}
    counts["remaining"] = len(queue)
    return dict(line=line, source_commit=source_commit, source_preflight_lock_sha256=source_preflight_lock_sha256,
                source_outcomes_sha256=source_outcomes_sha256, source_review_sha256=source_review_sha256,
                source_freeze_sha256=source_freeze_sha256, jobs_sha256=jobs_sha256, excluded=list(excluded),
                counts=counts, first_remaining=queue[0] if queue else None, remaining_count=len(queue),
                remaining_sha256=sha_text(",".join(queue)))


def load(path, jobs, jobs_sha256):
    """Validate a recovery manifest against the sealed manifest it was computed from. Returns (remaining ids, digest)."""
    path = Path(path)
    m = json.loads(path.read_text(encoding="utf-8"))
    require(m.get("jobs_sha256") == jobs_sha256, "Recovery manifest was built for a different jobs file")
    excluded = m.get("excluded")
    require(isinstance(excluded, list) and excluded, "Recovery manifest without exclusions")
    for e in excluded:
        require(set(e) >= {"job_id", "status", "worker_sha256", "row_sha256"} and e["status"] in STATUSES
                and re.fullmatch(r"[a-f0-9]{64}", e["worker_sha256"] or "")
                and (e["row_sha256"] is None or re.fullmatch(r"[a-f0-9]{64}", e["row_sha256"])),
                "Malformed recovery exclusion record")
        require((e["row_sha256"] is not None) == (e["status"] == "verified"), "A verified job needs its outcome row digest")
    queue = remaining_queue(jobs, [e["job_id"] for e in excluded])
    require(m.get("remaining_count") == len(queue) and m.get("remaining_sha256") == sha_text(",".join(queue))
            and m.get("first_remaining") == (queue[0] if queue else None), "Recovery queue digest mismatch")
    require(m.get("counts") == {**{s: sum(1 for e in excluded if e["status"] == s) for s in STATUSES}, "remaining": len(queue)},
            "Recovery counts mismatch")
    for key in ("source_commit", "source_preflight_lock_sha256", "source_outcomes_sha256", "source_review_sha256", "source_freeze_sha256"):
        require(re.fullmatch(r"[a-f0-9]{40}" if key == "source_commit" else r"[a-f0-9]{64}", m.get(key) or ""), f"Recovery manifest lacks {key}")
    return set(queue), sha_file(path)
