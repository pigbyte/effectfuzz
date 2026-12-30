"""Record one reviewed five-row empty-answer block in the sealed review ledger (silent_reviews.jsonl next to
outcomes.jsonl) through the sealed audit entry; nothing else is written. Run inside the frozen image with the same
FORMAL88_* environment as the launcher, the worktree read-only and only the mechanism preflight directory writable.

  python3 /patch/ack_silent_review.py TOKEN "REASON"

Checks before writing: the pending set is exactly {TOKEN} both with and without the frozen Segment-1 rows, the block
is reviewable and names the expected job ids; then prints both gate layers (outer: with the prior segment, as the
supervisor computes them; inner: current segment only, as formal88_session.live() does).
"""
import json
import sys
from pathlib import Path

sys.path[:0] = ["/wfx", "/wfx/experiments"]
TOKEN, REASON = sys.argv[1], sys.argv[2]
assert len(TOKEN) == 64 and REASON.strip(), "full token and a nonempty reason"

import formal88_v2  # noqa: E402,F401  (injects the V2 split map into the checkpoint audit at import)
from formal88_checkpoint_audit import audit_outcomes, load_prior_segment  # noqa: E402
from formal88_supervised_run import evaluate_gates  # noqa: E402

out = Path("/audit/mechanism/preflight/outcomes.jsonl")
summary = json.loads(Path("/audit/segment1/mechanism/summary.json").read_text(encoding="utf-8"))
current = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
prior = load_prior_segment(Path("/audit/segment1/mechanism/outcomes_segment1_reaudited.jsonl"),
                           summary["outcomes_sha256"], current)

before_with, before_without = audit_outcomes(out, prior_rows=prior), audit_outcomes(out)
pending_with, pending_without = sorted(before_with["unreviewed_segments"]), sorted(before_without["unreviewed_segments"])
assert pending_with == [TOKEN] == pending_without, f"pending blocks differ: {pending_with} vs {pending_without}"
seg = before_with["unreviewed_segments"][TOKEN]
assert seg == before_without["unreviewed_segments"][TOKEN] and seg["reviewable"], "block content differs or not reviewable"
print("block:", json.dumps({k: seg[k] for k in ("method", "job_ids", "reviewable")}, ensure_ascii=False))

audit_outcomes(out, prior_rows=prior, ack=TOKEN, reason=REASON)

after_with, after_without = audit_outcomes(out, prior_rows=prior), audit_outcomes(out)
ledger = [json.loads(l) for l in Path("/audit/mechanism/preflight/silent_reviews.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
outer = evaluate_gates(out, scorer_v2=True, prior_rows=prior)
inner = evaluate_gates(out, scorer_v2=True)
print(json.dumps({
    "ledger_records": len(ledger), "ledger_tokens": [r["token"] for r in ledger],
    "alerts_after": {"with_prior": after_with["silent_failure_alerts"], "without_prior": after_without["silent_failure_alerts"]},
    "historical_silent_maxima": after_with["historical_silent_maxima"],
    "outer_gate": {"passed": outer["passed"], "stop_reasons": outer["stop_reasons"]},
    "inner_gate": {"passed": inner["passed"], "stop_reasons": inner["stop_reasons"]},
}, ensure_ascii=False))
