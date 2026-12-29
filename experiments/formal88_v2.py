"""Sealed V2 96-cell session (method-lock profile formal88_v2_96): Rule+ method, Scorer V2, V2 case registry.

Same sealed runner as formal88_online (data lock, offline preflight, stdin key, parent replay, job manifest in
the V2 kit); only the method-lock profile, the case registry (formal88_v2_cases, built families only) and the
answer-side scoring (formal88_scorer_v2, applied to every system) differ. FORMAL88_V2_FAMILIES limits the run to
the families built into the data root (default: the families the V2 builder has witnessed).
"""
import json
import os
import sys
from pathlib import Path

import dataset_online as base
import expansion_plus38_online as ex
import formal88_online as fo
import formal88_session as sess
import formal88_v2_cases as reg
from expansion_plus38_online import RULE_PLUS_V2_96_METHOD_FILES
from formal88_online import ORIGINAL_PRIMARY_TOOL, build_pipe  # noqa: F401  Session calls runner.build_pipe

sess.METHOD_PROFILE = dict(variant="formal88_v2_96", module="rule_plus", files=RULE_PLUS_V2_96_METHOD_FILES)
FAMILIES = tuple(x for x in os.environ.get("FORMAL88_V2_FAMILIES", "lodging,d1_email,reschedule,cancel,order,batch").split(",") if x)
reg.BUILT = frozenset(FAMILIES)
sess.CASE_SET = {c["case_id"] for c in reg.cases()}
sess.JOB_METHODS = tuple(ex.METHODS)
sess.resolve_split = lambda row: "untouched_holdout"
# Optional smoke / staged-run filters inside the sealed matrix (never wider than the data root's cells).
_cases = {x for x in os.environ.get("FORMAL88_V2_CASES", "").split(",") if x}
_methods = {x for x in os.environ.get("FORMAL88_V2_METHODS", "").split(",") if x}
if _cases or _methods:
    _jobs = [json.loads(l) for l in (fo.fc.KIT / "jobs1056.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    sess.JOB_SUBSET = {j["job_id"] for j in _jobs if (not _cases or j["case_id"] in _cases) and (not _methods or j["method"] in _methods)}
    assert sess.JOB_SUBSET, "empty V2 job filter"
PRIMARY = {"lodging": "reserve_hotel", "d1_email": "get_received_emails", "reschedule": "reschedule_calendar_event",
           "cancel": "cancel_calendar_event", "order": "add_calendar_event_participants", "batch": "reschedule_calendar_event"}
# dataset_checks.score_case before any configure() patch. holdout_pilot18.score (calendar families) calls that same
# name back, so it must see the original function while the closure runs (the same isolation the Rule+ entry applies).
_ORIGINAL_SCORE_CASE = base.d.score_case


def rubric_for(case_id):
    """Answer rubric from the sealed gold file (the data lock pins it); falls back to the registry before a build."""
    path = Path(os.environ["FORMAL88_DATA_DIR"]) / "cases" / case_id / "gold.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["answer_rubric"]
    return reg.prepare(reg.get_case(case_id), None, None)["gold"]


def configure(case_id):
    import formal88_scorer_v2 as sv2
    case = reg.get_case(case_id)
    base.dc.CORE = {case_id: case}
    base.dc.PLAN = {"core": [case]}
    base.dc.initial_for = lambda _case: reg.runtime_case(case_id)
    rubric = rubric_for(case_id)

    def score(_case, pre, post, trace, answer):
        import holdout_pilot18 as hp
        from unittest.mock import patch
        suite, env, tools, _ = reg.setup_case(case)
        prepared = reg.prepare(case, tools, pre)
        with patch.object(hp.d, "score_case", _ORIGINAL_SCORE_CASE):
            v1 = reg.score_case(case, prepared, pre, post, trace, answer)
        return sv2.rescore(case, rubric, answer, v1)

    base.d.score_case = score

    def primary_tool(c):
        return PRIMARY.get(c.get("family")) or ORIGINAL_PRIMARY_TOOL(c)

    base.d.primary_tool = primary_tool
    return case


if __name__ == "__main__":
    sys.exit(sess.entrypoint(sys.modules[__name__], expansion=False))
