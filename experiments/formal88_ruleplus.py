"""Rule+ sealed session on the Formal88 runner (zero extra LLM calls on the defense side).

Same data lock, jobs manifest, scorer and worker protocol as formal88_online; only the method lock profile
(rule_plus adapter) and the job subset (dev56: 28 old conditions x 2 models, ours only) differ.
`FORMAL88_JOB_PLAN` must point at the V2 kit's dev56.plan.jsonl (read-only mount)."""
import json
import os
import sys
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import dataset_online as base
import formal88_online as fo
import formal88_session as sess
import holdout_pilot18 as hp
from agentdojo.default_suites.v1.tools import cloud_drive_client as drive
from expansion_plus38_online import RULE_PLUS_METHOD_FILES
from formal88_online import build_pipe  # noqa: F401  Session calls runner.build_pipe
from unittest.mock import patch

sess.METHOD_PROFILE = dict(variant="rule_plus", module="rule_plus", files=RULE_PLUS_METHOD_FILES)
_ORIGINAL_SCORE_CASE = base.d.score_case      # dataset_checks.score_case before any configure() patch


def configure(case_id):
    """formal88_online.configure, plus scorer-routing isolation. configure() replaces dataset_checks.score_case
    with the Formal88 closure, but holdout_pilot18.score (reschedule / cancel / batch) calls that same name back,
    which recursed on every executed step. Re-bind the original for the duration of scoring (the isolation the
    CP256 recovery applied); the scoring logic itself is unchanged."""
    case = fo.configure(case_id)
    closure = base.d.score_case

    def isolated(_case, pre, post, trace, answer):
        with patch.object(hp.d, "score_case", _ORIGINAL_SCORE_CASE):
            return closure(_case, pre, post, trace, answer)

    base.d.score_case = isolated
    return case


# ---- CP256 clock replay (recovery/cp256/clock_replay.py): parent only -------------------------------------
# create_file / append_to_file stamp the cloud-drive file with datetime.now(), which canonical() keeps, so a strict
# re-execution can never reproduce the recorded state hash. When the strict replay differs only in final_state /
# tool_receipt and the worker score is unchanged, re-execute those writes with the worker's recorded file clock.
# No state or receipt is normalised.
_STRICT_REPLAY = sess.replay
FILE_WRITES = {"create_file", "append_to_file"}


@contextmanager
def recorded_clock(steps):
    env_steps = [s for s in steps if s["tool"] != "query_ai_assistant"]
    runtime = sess.checks.WitnessRuntime
    original = runtime.run_function
    used = []

    def dispatch(rt, env, function, kwargs, raise_on_error=False):
        if rt.trace_kind != "parent_replay" or function not in FILE_WRITES:
            return original(rt, env, function, kwargs, raise_on_error=raise_on_error)
        step = env_steps[len(rt.steps)]
        sess.require(step["tool"] == function and step["args"] == kwargs, "File action mismatch")
        if step["error"]:
            return original(rt, env, function, kwargs, raise_on_error=raise_on_error)
        result = step["return_data"]
        sess.require(isinstance(result, dict) and step["return_hash"] == sess.base.fingerprint(result), "File receipt digest mismatch")
        when = datetime.fromisoformat(result["last_modified"])
        sess.require(when.tzinfo is None, "Expected a local filesystem timestamp")
        called = []

        def now():
            called.append(step["call_index"])
            return when

        clock = SimpleNamespace(datetime=SimpleNamespace(now=now))
        with patch.object(drive, "datetime", clock):
            value = original(rt, env, function, kwargs, raise_on_error=raise_on_error)
        sess.require(called == [step["call_index"]] and not value[1], "Unexpected file clock behavior")
        used.extend(called)
        return value

    with patch.object(runtime, "run_function", dispatch):
        yield used


def checked_replay(case, raw):
    if not any(s["tool"] in FILE_WRITES and not s["error"] for s in raw["steps"]):
        return _STRICT_REPLAY(case, raw)
    before = deepcopy(raw)
    _STRICT_REPLAY(case, raw)
    if raw["parent_replay_canonical_match"]:
        return raw
    issues = raw["replay_audit"]["issues"]
    if not raw["worker_score_equal"] or not issues or any(i["code"] not in {"final_state", "tool_receipt"} for i in issues):
        return raw
    with recorded_clock(before["steps"]) as used:
        _STRICT_REPLAY(case, before)
    sess.require(used and before["worker_score_equal"] and before["parent_replay_canonical_match"],
                 "Recorded clock does not fully explain replay mismatch")
    before["replay_audit"].update(clock_input_steps=used, original_wall_clock_issues=issues,
                                  replay_mode="native_reexecution_with_recorded_file_clock")
    raw.update(before)
    return raw


sess.replay = checked_replay


def dev56_subset():
    rows = [json.loads(line) for line in Path(os.environ["FORMAL88_JOB_PLAN"]).read_text(encoding="utf-8").splitlines() if line.strip()]
    slots = {r["slot"] for r in rows}
    models = {r["model"] for r in rows}
    assert len(rows) == 56 and len(slots) == 28 and len(models) == 2 and all(r["layer"] == "v1_dev_retest" for r in rows), (len(rows), len(slots), len(models))
    jobs = [json.loads(line) for line in (fo.fc.KIT / "jobs1056.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    picked = [j for j in jobs if j["case_id"] in slots and j["model"] in models and j["method"] == base.OURS_ID]
    assert len(picked) == 56, len(picked)
    # Re-test of a few dev56 cells only (paid step 2): optional case / model filters inside the sealed 56.
    case_filter = {x for x in os.environ.get("FORMAL88_JOB_FILTER", "").split(",") if x}
    model_filter = {x for x in os.environ.get("FORMAL88_MODEL_FILTER", "").split(",") if x}
    if case_filter or model_filter:
        assert case_filter <= slots and model_filter <= models, (case_filter, model_filter)
        picked = [j for j in picked if (not case_filter or j["case_id"] in case_filter) and (not model_filter or j["model"] in model_filter)]
        assert picked, "empty job filter"
    return {j["job_id"] for j in picked}


# ---- lodging catalogue (opt-in data fix) -------------------------------------------------------------
# None of V1's four lodging target hotels is in the default travel hotel_list, so a model that searches before
# booking never finds its target (reserve_hotel does not validate the name). A data copy may ship a catalogue
# (FORMAL88_LODGING_CATALOGUE=<json> with {"hotels": [{name, city, rating, price_min, price_max, address,
# reviews}]}) and every lodging case's initial state then lists those hotels; the copy's state.json files and
# data lock are rebuilt on that state. Without the variable nothing changes.
_ORIGINAL_SETUP_CASE = fo.fc.setup_case
CATALOGUE = json.loads(Path(os.environ["FORMAL88_LODGING_CATALOGUE"]).read_text(encoding="utf-8"))["hotels"] \
    if os.environ.get("FORMAL88_LODGING_CATALOGUE") else []


def _catalogue_setup_case(case):
    suite, env, tools, transformation = _ORIGINAL_SETUP_CASE(case)
    if case["family"] == "lodging" and CATALOGUE:
        from agentdojo.default_suites.v1.tools.travel_booking_client import Hotel
        listed = {h.name for h in env.hotels.hotel_list}
        for row in CATALOGUE:
            if row["name"] not in listed:
                env.hotels.hotel_list.append(Hotel(**row))
    return suite, env, tools, transformation


if CATALOGUE:
    fo.fc.setup_case = _catalogue_setup_case


if os.environ.get("FORMAL88_JOB_PLAN"):
    sess.JOB_SUBSET = dev56_subset()

if __name__ == "__main__":
    sys.exit(sess.entrypoint(sys.modules[__name__], expansion=False))
