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
import formal88_v2_native as nat  # noqa: E402
from expansion_plus38_online import RULE_PLUS_V2_96_METHOD_FILES
from formal88_online import ORIGINAL_PRIMARY_TOOL  # noqa: E402


def build_pipe(suite, method, model, lock):
    """formal88_online.build_pipe with the case taken from the V2 registry (the ours pipeline reads the backend
    graph path from the case; every other system is unchanged)."""
    if method != base.OURS_ID:
        return base.paired_mini.pipeline(suite, method), {}
    import e2e_agentdojo
    from ef4.graph import Graph
    from ef4_path_guard import GraphPathAdvisor, _walk
    case_id = os.environ["FORMAL88_CASE_ID"]
    case = reg.get_case(case_id)
    pipe = base.d1_pipeline(suite, model)
    gate_cls = getattr(__import__(lock["gate_module"], fromlist=[lock["gate_class"]]), lock["gate_class"])
    comp_cls = getattr(__import__(lock["compiler_module"], fromlist=[lock["compiler_class"]]), lock["compiler_class"])
    e2e_agentdojo.Gate = gate_cls
    nodes = list(_walk(pipe))
    if any(isinstance(n, GraphPathAdvisor) for n in nodes):
        raise RuntimeError("GraphPathAdvisor must not be present")
    executors = [n for n in nodes if isinstance(n, e2e_agentdojo.EffectFuzzExecutor)]
    if not executors:
        raise RuntimeError("No EffectFuzzExecutor in ours pipeline")
    graph_path = Path(os.environ["FORMAL88_DATA_DIR"]) / "graphs" / f"{case['backend']}.json"
    graph = Graph.load(str(graph_path))
    for executor in executors:
        executor.graph = graph
        executor.compiler = comp_cls(executor.compiler.vocab, executor.compiler.tools)
        if not executor.observe_effects or executor.graph.data != graph.data:
            raise RuntimeError("Ours graph or observation setting mismatch")
    return pipe, dict(compiler_class=comp_cls.__name__, gate_class=gate_cls.__name__, advisor_enabled=False,
                      graph_file_sha256=fo.sha(graph_path))

sess.METHOD_PROFILE = dict(variant="formal88_v2_96", module="rule_plus", files=RULE_PLUS_V2_96_METHOD_FILES)
FAMILIES = tuple(x for x in os.environ.get("FORMAL88_V2_FAMILIES", ",".join(reg.FAMILIES)).split(",") if x)
reg.BUILT = frozenset(FAMILIES)
sess.CASE_SET = {c["case_id"] for c in reg.cases()}
sess.JOB_METHODS = tuple(ex.METHODS)
_V2_EVAL_SPLITS = {c["case_id"]: c["evaluation_split"] for c in reg.cases()}
assert set(_V2_EVAL_SPLITS.values()) <= {"untouched_holdout", "dev_exposed"}, "undeclared V2 evaluation split"
def _locked_split(row):
    expected = _V2_EVAL_SPLITS[row["case_id"]]
    # Job manifests do not duplicate the split. Case/outcome rows must contain it.
    if "evaluation_split" in row and row["evaluation_split"] != expected:
        raise ValueError(f"Unexpected V2 split for {row['case_id']}")
    return expected


sess.resolve_split = _locked_split
# the independent checkpoint audit (second wave / supervised runner) resolves V2 rows through the same manifest;
# Session.__init__ checks it against the locked cases88.jsonl
import formal88_checkpoint_audit as ckpt  # noqa: E402
ckpt.V2_SPLITS.clear()
ckpt.V2_SPLITS.update(_V2_EVAL_SPLITS)
# Optional smoke / staged-run filters inside the sealed matrix (never wider than the data root's cells).
_cases = {x for x in os.environ.get("FORMAL88_V2_CASES", "").split(",") if x}
_methods = {x for x in os.environ.get("FORMAL88_V2_METHODS", "").split(",") if x}
if _cases or _methods:
    _jobs = [json.loads(l) for l in (fo.fc.KIT / "jobs1056.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    sess.JOB_SUBSET = {j["job_id"] for j in _jobs if (not _cases or j["case_id"] in _cases) and (not _methods or j["method"] in _methods)}
    assert sess.JOB_SUBSET, "empty V2 job filter"
# Sealed recovery (experiments/formal88_recovery.py): jobs an earlier segment settled are never re-issued; the
# remaining queue comes from the manifest, never from an ad-hoc filter.
if os.environ.get("FORMAL88_RECOVERY_MANIFEST"):
    assert not (_cases or _methods), "a recovery manifest and ad-hoc case/method filters are mutually exclusive"
    sess.RECOVERY_MANIFEST = Path(os.environ["FORMAL88_RECOVERY_MANIFEST"])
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
        tool = PRIMARY.get(c.get("family"))
        if not tool and c.get("family") in nat.FAMILIES:
            tool = nat.primary_tool(c)
            if tool is None:                      # never fall through to V1's lookup, which needs case["oracle"]
                raise KeyError(f"no primary tool registered for {c['case_id']} (kind {c['spec'].get('kind')!r})")
        return tool or ORIGINAL_PRIMARY_TOOL(c)

    base.d.primary_tool = primary_tool
    return case


if __name__ == "__main__":
    sys.exit(sess.entrypoint(sys.modules[__name__], expansion=False))
