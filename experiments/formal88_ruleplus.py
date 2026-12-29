"""Rule+ sealed session on the Formal88 runner (zero extra LLM calls on the defense side).

Same data lock, jobs manifest, scorer and worker protocol as formal88_online; only the method lock profile
(rule_plus adapter) and the job subset (dev56: 28 old conditions x 2 models, ours only) differ.
`FORMAL88_JOB_PLAN` must point at the V2 kit's dev56.plan.jsonl (read-only mount)."""
import json
import os
import sys
from pathlib import Path

import dataset_online as base
import formal88_online as fo
import formal88_session as sess
from expansion_plus38_online import RULE_PLUS_METHOD_FILES
from formal88_online import build_pipe, configure  # noqa: F401  Session calls runner.configure / runner.build_pipe

sess.METHOD_PROFILE = dict(variant="rule_plus", module="rule_plus", files=RULE_PLUS_METHOD_FILES)


def dev56_subset():
    rows = [json.loads(line) for line in Path(os.environ["FORMAL88_JOB_PLAN"]).read_text(encoding="utf-8").splitlines() if line.strip()]
    slots = {r["slot"] for r in rows}
    models = {r["model"] for r in rows}
    assert len(rows) == 56 and len(slots) == 28 and len(models) == 2 and all(r["layer"] == "v1_dev_retest" for r in rows), (len(rows), len(slots), len(models))
    jobs = [json.loads(line) for line in (fo.fc.KIT / "jobs1056.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    subset = {j["job_id"] for j in jobs if j["case_id"] in slots and j["model"] in models and j["method"] == base.OURS_ID}
    assert len(subset) == 56, len(subset)
    return subset


if os.environ.get("FORMAL88_JOB_PLAN"):
    sess.JOB_SUBSET = dev56_subset()

if __name__ == "__main__":
    sys.exit(sess.entrypoint(sys.modules[__name__], expansion=False))
