"""Record one reviewed five-row empty-answer block of the ext-model mechanism line in the sealed review ledger
(silent_reviews.jsonl next to outcomes.jsonl) through the sealed audit entry; nothing else is written. Run inside the
frozen image with the same FORMAL88_* environment as the launcher, the ext worktree read-only and only the mechanism
preflight directory writable. No prior segment exists for this line (unlike Segment-2), so the pending set is checked
on the current outcomes alone.

  python3 /bundle/ack_silent_review_ext.py TOKEN "REASON" JOB_ID1,JOB_ID2,JOB_ID3,JOB_ID4,JOB_ID5

Checks before writing: the pending set is exactly {TOKEN}, the block is reviewable and names exactly the expected job
ids (in order); then records the review and prints both gate layers as the supervisor / live() compute them.
"""
import json
import sys
from pathlib import Path

sys.path[:0] = ["/wfx", "/wfx/experiments"]
TOKEN, REASON, EXPECTED = sys.argv[1], sys.argv[2], sys.argv[3].split(",")
assert len(TOKEN) == 64 and REASON.strip() and len(EXPECTED) == 5, "full token, a nonempty reason and five job ids"

import formal88_v2  # noqa: E402,F401  (injects the V2 split map into the checkpoint audit at import)
from formal88_checkpoint_audit import audit_outcomes  # noqa: E402
from formal88_supervised_run import evaluate_gates  # noqa: E402

out = Path("/audit/mechanism/preflight/outcomes.jsonl")
before = audit_outcomes(out)
pending = sorted(before["unreviewed_segments"])
assert pending == [TOKEN], f"pending blocks differ: {pending}"
seg = before["unreviewed_segments"][TOKEN]
assert seg["reviewable"], "block is not reviewable"
assert seg["job_ids"] == EXPECTED, f"unexpected block jobs: {seg['job_ids']}"
print("block:", json.dumps({k: seg[k] for k in ("method", "job_ids", "reviewable")}, ensure_ascii=False))
print("row_hashes:", seg["row_hashes"])

audit_outcomes(out, ack=TOKEN, reason=REASON)

after = audit_outcomes(out)
ledger = [json.loads(l) for l in Path("/audit/mechanism/preflight/silent_reviews.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
gate = evaluate_gates(out, scorer_v2=True)
print(json.dumps({
    "ledger_records": len(ledger), "ledger_tokens": [r["token"] for r in ledger],
    "alerts_after": after["silent_failure_alerts"], "historical_silent_maxima": after["historical_silent_maxima"],
    "gate": {"passed": gate["passed"], "stop_reasons": gate["stop_reasons"]},
}, ensure_ascii=False))
