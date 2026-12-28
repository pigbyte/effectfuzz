"""Parent only. Supply a recorded external clock input; never normalize a state or receipt."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from agentdojo.default_suites.v1.tools import cloud_drive_client as drive
import formal88_session as frozen
from formal88_session import require

STRICT = frozen.replay
WRITES = {"create_file", "append_to_file"}


@contextmanager
def recorded_clock(steps):
    # Same exclusion as frozen.replay for this pinned suite. The helper does not touch the environment.
    env_steps = [s for s in steps if s["tool"] != "query_ai_assistant"]
    runtime = frozen.checks.WitnessRuntime
    original = runtime.run_function
    used = []

    def dispatch(rt, env, function, kwargs, raise_on_error=False):
        if rt.trace_kind != "parent_replay" or function not in WRITES:
            return original(rt, env, function, kwargs, raise_on_error=raise_on_error)
        step = env_steps[len(rt.steps)]
        require(step["tool"] == function and step["args"] == kwargs, "File action mismatch")
        if step["error"]:
            return original(rt, env, function, kwargs, raise_on_error=raise_on_error)
        result = step["return_data"]
        require(isinstance(result, dict) and step["return_hash"] == frozen.base.fingerprint(result),
                "File receipt digest mismatch")
        when = datetime.fromisoformat(result["last_modified"])
        require(when.tzinfo is None, "Expected a local filesystem timestamp")
        called = []

        def now():
            called.append(step["call_index"])
            return when

        # Only this module's datetime reference, only during this native operation.
        clock = SimpleNamespace(datetime=SimpleNamespace(now=now))
        with patch.object(drive, "datetime", clock):
            value = original(rt, env, function, kwargs, raise_on_error=raise_on_error)
        require(called == [step["call_index"]] and not value[1], "Unexpected file clock behavior")
        used.extend(called)
        return value

    with patch.object(runtime, "run_function", dispatch):
        yield used


def checked_replay(case, raw):
    if not any(s["tool"] in WRITES and not s["error"] for s in raw["steps"]):
        return STRICT(case, raw)
    before = deepcopy(raw)
    STRICT(case, raw)
    if raw["parent_replay_canonical_match"]:
        return raw
    issues = raw["replay_audit"]["issues"]
    if not raw["worker_score_equal"] or not issues or any(
            i["code"] not in {"final_state", "tool_receipt"} for i in issues):
        return raw
    with recorded_clock(before["steps"]) as used:
        STRICT(case, before)
    require(used and before["worker_score_equal"] and before["parent_replay_canonical_match"],
            "Recorded clock does not fully explain replay mismatch")
    before["replay_audit"].update(clock_input_steps=used, original_wall_clock_issues=issues,
                                  replay_mode="native_reexecution_with_recorded_file_clock")
    raw.update(before)
    return raw
