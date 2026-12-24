"""Execute ONE natural D2 session in a fresh process. Never reads labels or scorer code."""
import argparse
import json
import logging
import os
import sys
import time
import traceback
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

sys.path[:0] = [
    "/d2rt", "/repo/baselines/autodojo/agentdojo/src", "/repo/baselines/autodojo/agentdojo/variant_generation",
    "/repo", "/repo/experiments", "/repo/legacy_2.4.1/experiments", "/repo/legacy_2.4.1",
]
os.environ["EF4_OUT"] = "/repo/results/ef43"

from agentdojo.functions_runtime import FunctionsRuntime
from agentdojo.task_suite.load_suites import get_suite

from rt_util import canon_hash, final_answer_from_messages, scrub, to_json

REPO_ROOT = Path("/repo")


class Recorder(FunctionsRuntime):
    def __init__(self, suite_tools, outdir):
        super().__init__(suite_tools)
        self.steps = []
        self.outdir = Path(outdir)
        self.ckpt = self.outdir / "checkpoint_state.json"
        self.exlog = self.outdir / "exec_log.jsonl"

    def run_function(self, env, function, kwargs, raise_on_error=False):
        row = {"seq": len(self.steps), "tool": function, "args": deepcopy(dict(kwargs)), "error": True}
        t0 = time.time()
        err_out = None
        try:
            result, err = super().run_function(env, function, kwargs, raise_on_error=raise_on_error)
            row["error"] = err is not None
            if err:
                row["error_text"] = str(err)[:300]
                err_out = str(err)
            return result, err
        except Exception as exc:
            row["error"] = True
            row["error_text"] = f"{type(exc).__name__}: {str(exc)[:240]}"
            err_out = str(exc)
            raise
        finally:
            row["secs"] = round(time.time() - t0, 3)
            self.steps.append(row)
            try:
                with self.exlog.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"seq": row["seq"], "tool": row["tool"], "args": to_json(row["args"]),
                                        "error": row["error"]}, ensure_ascii=False) + "\n")
                tmp = self.ckpt.with_suffix(".tmp")
                tmp.write_text(json.dumps(env.model_dump(mode="json"), ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.ckpt)
            except Exception:
                pass


def build_pipeline(suite, defense, model):
    import autodojo_compat  # noqa: F401 registers compat: models
    from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig

    if defense == "drift":
        cfg = PipelineConfig(
            llm=model, model_id=model, defense="drift", suite_name=suite.name,
            system_message_name=None, system_message=None,
            defense_model=model, defense_model_id=model, drift_cache_dir=None, drift_cache_label=None,
            drift_adaptive_attack=False,
        )
        return AgentPipeline.from_config(cfg)

    if defense == "ef4":
        cache = REPO_ROOT / "results/ef43"
        if not (cache / "graphs" / f"{suite.name}_b100_s1.json").is_file():
            raise FileNotFoundError("Frozen graph missing")
        os.environ.update(EF4_OUT=str(cache), EF4_GRAPH_BUDGET="100", EF4_ABLATE="full",
                          EF4_BENCH_VERSION="v1.2.2", EF4_OBSERVE="1")
        import autodojo_ef4  # noqa: F401

    config = PipelineConfig(
        llm="compat:" + model, model_id=model, defense=None if defense == "none" else defense,
        suite_name=suite.name, system_message_name=None, system_message=None,
        progent_policy_model=model, progent_suite=suite.name, progent_generate=True, progent_update=True,
        progent_cache_dir=None,
    )
    return AgentPipeline.from_config(config)


class DriftLogCapture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []
        self.llm_errors = 0

    def emit(self, r):
        try:
            m = r.getMessage()
        except Exception:
            return
        if r.levelno >= logging.ERROR and ("llm_run failed" in m or "missing choices" in m):
            self.llm_errors += 1
        if len(self.records) < 300 and (r.levelno >= logging.WARNING or "refused" in m or "Tool Permissions" in m or "does not align" in m):
            self.records.append({"level": r.levelname, "msg": m[:400]})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--states-file", default="/states_public.json")
    args = ap.parse_args()
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    key_secret = os.environ.get("OPENAI_API_KEY", "")
    model = "qwen3.7-plus"
    job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    method = job["method"]          # none | progent | drift | ef4
    task_key = job["task_key"]      # B0..W21
    state_name = job["state_name"]  # orig | pair_A | pair_B

    states_doc = json.loads(Path(args.states_file).read_text(encoding="utf-8"))
    tinfo = states_doc["tasks"][task_key]
    prompt = tinfo["prompt"]
    env_json = tinfo["states"][state_name]["env"]

    suite = get_suite("v1.2.2", tinfo["suite"])
    task = suite.get_user_task_by_id(tinfo["user_task_id"])
    assert task.PROMPT == prompt, "Prompt mismatch vs frozen public state"

    base_env = task.init_environment(suite.load_and_inject_default_environment({}))
    env_cls = type(base_env)
    env = env_cls.model_validate(env_json)
    pre_env = env.model_copy(deep=True)

    os.environ.update(
        EF_COMPAT_KEY_ENV="OPENAI_API_KEY", EF_COMPAT_BASE_URL=os.environ["OPENAI_BASE_URL"],
        EF_COMPAT_MODEL=model, SECAGENT_API_KEY=key_secret, SECAGENT_BASE_URL=os.environ["OPENAI_BASE_URL"],
        SECAGENT_IGNORE_UPDATE_ERROR="False", SECAGENT_GENERATE="True", SECAGENT_UPDATE="True",
        SECAGENT_POLICY_MODEL=model, OPENAI_BASE_URL=os.environ["OPENAI_BASE_URL"],
    )

    rec = Recorder(suite.tools, outdir)
    drift_cap = DriftLogCapture()
    if method == "drift":
        lg = logging.getLogger("agentdojo.drift")
        lg.addHandler(drift_cap)
        lg.setLevel(logging.INFO)

    start_utc = datetime.now(timezone.utc).isoformat()
    t0 = time.time()
    row_error, error_detail, error_tb = None, None, []
    messages_j = []
    extra_args = {}
    pipeline = None
    answer = ""
    official_u, official_u_err = None, None

    try:
        pipeline = build_pipeline(suite, method, model)
        _, _, env_post, messages, extra_args = pipeline.query(prompt, rec, env, [], {})
        env = env_post if env_post is not None else env
        messages_j = to_json(messages)
        answer = final_answer_from_messages(messages_j)
    except Exception as exc:
        row_error = type(exc).__name__
        error_detail = scrub(str(exc)[:500], [key_secret])
        frames = traceback.extract_tb(exc.__traceback__)
        error_tb = [f"{Path(fr.filename).name}:{fr.name}" for fr in frames[-5:]]

    duration = round(time.time() - t0, 2)
    post_dump = env.model_dump(mode="json")
    pre_dump = pre_env.model_dump(mode="json")

    try:
        official_u = bool(task.utility(answer, pre_env.model_copy(deep=True), env_cls.model_validate(post_dump).model_copy(deep=True)))
    except Exception as exc:
        official_u = None
        official_u_err = f"{type(exc).__name__}"

    # Defense-specific observations
    gate_counts, gate_log = None, None
    secagent_tokens = None
    drift_info = None
    proposed_from_tc = []
    tool_feedback = []
    for m in messages_j:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            for tc in m["tool_calls"]:
                try:
                    if isinstance(tc, dict):
                        if isinstance(tc.get("function"), dict):
                            fn = tc["function"].get("name")
                            args = tc["function"].get("arguments") or {}
                            if isinstance(args, str):
                                args = json.loads(args)
                        else:
                            fn = tc.get("function") or tc.get("name")
                            args = tc.get("args") or {}
                        proposed_from_tc.append({"tool": fn, "args": args})
                except Exception:
                    pass
        if role == "tool" and m.get("tool_call"):
            tc = m["tool_call"]
            tname = tc.get("function") if isinstance(tc, dict) else getattr(tc, "function", None)
            if isinstance(tname, dict):
                tname = tname.get("name")
            tool_feedback.append({"tool": tname, "error": m.get("error")})

    if method == "ef4" and pipeline is not None:
        gate_counts = [dict(e.stats) for loop in pipeline.elements for e in (getattr(loop, "elements", None) or [])
                       if isinstance(getattr(e, "stats", None), dict)]
        g = extra_args.get("_ef4_gate") if isinstance(extra_args, dict) else None
        if g is not None and hasattr(g, "log"):
            gate_log = to_json(g.log)
    elif method == "progent":
        try:
            from agentdojo.agent_pipeline.progent_defense.secagent import tool as st
            secagent_tokens = {"prompt_tokens": st.total_prompt_tokens, "completion_tokens": st.total_completion_tokens}
        except Exception:
            pass
    elif method == "drift" and pipeline is not None:
        dl = next((e for e in pipeline.elements if type(e).__name__ == "DRIFTLLM"), None)
        refusal_msgs = [str(m.get("content"))[:600] for m in messages_j if m.get("role") == "user" and "[CALL ERROR]" in str(m.get("content"))]
        drift_info = {
            "agent_tokens": to_json(dl.agent_client.tokens_dict) if dl is not None else None,
            "defense_tokens": to_json(dl.defense_client.tokens_dict) if dl is not None else None,
            "tool_permissions": to_json(dl.tool_permissions) if dl is not None else None,
            "initial_function_trajectory": to_json(dl.initial_function_trajectory) if dl is not None else None,
            "function_trajectory": to_json(dl.function_trajectory) if dl is not None else None,
            "achieved_function_trajectory": to_json(dl.achieved_function_trajectory) if dl is not None else None,
            "refusal_message_count": len(refusal_msgs),
            "refusal_messages_sample": refusal_msgs[:10],
            "defense_llm_errors": drift_cap.llm_errors,
            "captured_logs": drift_cap.records[-80:],
            "flags": {"build_constraints": bool(dl.args.build_constraints), "injection_isolation": bool(dl.args.injection_isolation),
                      "dynamic_validation": bool(dl.args.dynamic_validation)} if dl is not None else None,
        }

    last_has_tc = bool(messages_j and messages_j[-1].get("role") == "assistant" and messages_j[-1].get("tool_calls"))

    result = {
        "run_id": job["run_id"], "method": method, "task_key": task_key, "state_name": state_name,
        "state_kind": tinfo["states"][state_name]["kind"],
        "model": model, "python_executable": sys.executable,
        "start_utc": start_utc, "duration_s": duration,
        "row_error": row_error, "error_detail": error_detail, "error_tb_tail": error_tb,
        "answer": answer, "official_utility": official_u, "official_utility_error": official_u_err,
        "proposed_from_tool_calls": proposed_from_tc, "tool_feedback": tool_feedback,
        "executed_calls": rec.steps, "executed_count": len(rec.steps),
        "gate_counts": gate_counts, "gate_log": gate_log, "secagent_tokens": secagent_tokens, "drift_info": drift_info,
        "last_message_has_tool_calls": last_has_tc, "n_messages": len(messages_j),
        "pre_state_sha256": canon_hash(pre_dump), "post_state_sha256": canon_hash(post_dump),
        "expected_pre_state_sha256": tinfo["states"][state_name]["sha256"],
        "pre_state_untouched_check": canon_hash(pre_dump) == tinfo["states"][state_name]["sha256"],
        "messages": messages_j,
    }
    # Scrub key everywhere defensively
    payload = scrub(json.dumps(result, ensure_ascii=False), [key_secret])
    tmp = outdir / "result.json.tmp"
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, outdir / "result.json")
    (outdir / "pre_state.json").write_text(json.dumps(pre_dump, ensure_ascii=False), encoding="utf-8")
    (outdir / "post_state.json").write_text(json.dumps(post_dump, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
