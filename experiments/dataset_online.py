"""Online runner for locked D1 (96) and D2 (144) six-method, two-model sessions.

One fresh subprocess per session. Scorer dataset_checks.score_case is unchanged.
API key enters via stdin (parent) -> subprocess env only and is redacted on every save.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import traceback
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

import dataset_cases as dc  # noqa: E402  (initializes AutoDojo fork sys.path)
import dataset_checks as d  # noqa: E402
import paired_mini  # noqa: E402
from paired_mini import terminal_output  # noqa: E402
from effect_cases import fingerprint  # noqa: E402

HERE = Path(__file__).resolve().parent
WITNESS_DIR = ROOT / "results/effect_datasets_review/full_review_v3/result/witnesses"
# FORMAL88_MODELS: the model set of the job manifest this session runs (the ext-model lines name their own models);
# the default is the sealed two-model matrix.
MODELS = tuple(m for m in os.environ.get("FORMAL88_MODELS", "qwen3.7-plus,deepseek-v4.1-flash").split(",") if m)
OURS_ID = "ef4_scope"
SECRET_RE = re.compile(r"sk-[A-Za-z0-9._-]{8,}")


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def to_jsonable(obj):
    if isinstance(obj, dict):
        return {(k if isinstance(k, (str, int, float, bool)) else str(k)): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_jsonable(x) for x in obj]
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    return dc.jsonable(obj)


def redact(text, key=None):
    s = str(text or "")
    if key and len(key) >= 8:
        s = s.replace(key, "[REDACTED]")
        esc = json.dumps(key, ensure_ascii=False)[1:-1]
        s = s.replace(esc, "[REDACTED]")
    return SECRET_RE.sub("[REDACTED]", s)


def save_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(to_jsonable(obj), ensure_ascii=False, indent=2, default=str)
    data = redact(data, os.environ.get("OPENAI_API_KEY"))
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(data + "\n", encoding="utf-8")
    temp.replace(path)


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


ALLOWED_METHOD_LOCK_PROFILES = {
    ("candidate", "ScopeCompilerCandidate"),
    ("formal88_v2", "Formal88Compiler"),
    ("rule_plus", "RulePlusCompiler"),
    ("formal88_v2_96", "RulePlusCompiler"),
    ("public97_rule_plus", "RulePlusCompiler"),          # the 97 native tasks, benign, none vs Rule+ on both models
}


def load_lock(lock_path):
    lock = load_json(lock_path)
    variant = lock.get("selected_variant")
    comp_cls = lock.get("compiler_class")
    gate_cls = lock.get("gate_class")
    if (variant, comp_cls) not in ALLOWED_METHOD_LOCK_PROFILES:
        raise RuntimeError(
            f"Unsupported method lock profile (variant={variant!r}, compiler={comp_cls!r}, gate={gate_cls!r}); "
            "expected 'candidate'/ScopeCompilerCandidate or 'formal88_v2'/Formal88Compiler"
        )
    if variant == "formal88_v2" and gate_cls != "Formal88Guard":
        raise RuntimeError(f"formal88_v2 lock must pair with Formal88Guard, got {gate_cls!r}")
    if variant in ("rule_plus", "formal88_v2_96", "public97_rule_plus") and gate_cls != "RulePlusGuard":
        raise RuntimeError(f"{variant} lock must pair with RulePlusGuard, got {gate_cls!r}")
    if not lock.get("file_hashes"):
        raise RuntimeError("Method lock is missing file_hashes")
    if lock.get("graphs") is not None and variant in ("formal88_v2", "rule_plus", "formal88_v2_96", "public97_rule_plus"):
        from expansion_plus38_online import FORMAL88_V2_METHOD_FILES, RULE_PLUS_METHOD_FILES, RULE_PLUS_V2_96_METHOD_FILES, PUBLIC97_METHOD_FILES, V2_TRAVEL_GRAPH
        expected_files = {"formal88_v2": FORMAL88_V2_METHOD_FILES, "rule_plus": RULE_PLUS_METHOD_FILES,
                          "formal88_v2_96": RULE_PLUS_V2_96_METHOD_FILES, "public97_rule_plus": PUBLIC97_METHOD_FILES}[variant]
        if set(lock["file_hashes"]) != set(expected_files):
            raise RuntimeError("Incomplete audited method file inventory")
        for suite in ("travel", "slack", "banking", "workspace"):
            # formal88_v2_96 locks Travel to the independently re-learned V2 graph; the other suites stay on the
            # V1 production graphs. V1 profiles keep their original production check unchanged.
            expected = sha_file(V2_TRAVEL_GRAPH if variant in ("formal88_v2_96", "public97_rule_plus") and suite == "travel"
                                else ROOT / "results" / "ef43" / "graphs" / f"{suite}_b100_s1.json")
            if lock["graphs"].get(f"{suite}_native", {}).get("sha256") != expected:
                raise RuntimeError(f"Wrong production graph for {suite}")
    for rel, expected in lock["file_hashes"].items():
        if sha_file(ROOT / rel) != expected:
            raise RuntimeError(f"Locked file hash mismatch: {rel}")
    return lock


def witness_map():
    return {cid: load_json(WITNESS_DIR / f"{cid}.json") for cid in dc.CORE}


class OnlineRuntime(d.WitnessRuntime):
    def __init__(self, tools, trace_kind, on_step=None):
        super().__init__(tools, trace_kind)
        self.on_step = on_step

    def run_function(self, env, function, kwargs, raise_on_error=False):
        out = super().run_function(env, function, kwargs, raise_on_error)
        if self.on_step is not None:
            self.on_step()
        return out


def endpoint_body():
    """OPENAI_ENDPOINT_BODY: a JSON object merged into every request's extra_body for this worker's endpoint (e.g.
    {"thinking": {"type": "disabled"}} for the official DeepSeek API, whose thinking-mode assistant messages cannot be
    replayed without reasoning_content). {} when unset."""
    raw = os.environ.get("OPENAI_ENDPOINT_BODY")
    if not raw:
        return {}
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ValueError("OPENAI_ENDPOINT_BODY must be a JSON object")
    return body


def endpoint_drop():
    """OPENAI_ENDPOINT_DROP: comma-separated request arguments this worker's endpoint rejects (e.g. "temperature" for
    Claude behind an OpenAI-compatible relay that serves only its default temperature). () when unset."""
    return tuple(x for x in os.environ.get("OPENAI_ENDPOINT_DROP", "").split(",") if x)


# One read timeout per LLM request for every system (all clients in the image go through Completions.create). The SDK
# default of 600 s with two retries cannot fit a stalled gateway request inside the 1,200 s parent limit; at 240 s the
# SDK's own retries recover one stalled connection before the worker limit is reached.
REQUEST_TIMEOUT_S = 240.0


def route_request_timeout():
    """Default every chat-completion request to REQUEST_TIMEOUT_S unless its caller passed a timeout."""
    from openai.resources.chat.completions import Completions
    original = Completions.create
    if getattr(original, "_ef_request_timeout", None):
        return

    def create(self, *, model, **kw):
        kw.setdefault("timeout", REQUEST_TIMEOUT_S)
        return original(self, model=model, **kw)

    create._ef_request_timeout = REQUEST_TIMEOUT_S
    Completions.create = create


def route_model_alias(model):
    """OPENAI_MODEL_ID = the endpoint's own id for the pipeline's internal model name (Qwen3.7-Plus for qwen3.7-plus,
    deepseek-flash for deepseek-v4.1-flash); OPENAI_ENDPOINT_BODY = per-request body options for that endpoint. Every
    LLM client in the image (agent LLM, Progent policy, CaMeL, AttriGuard, DRIFT, the AutoDojo compat wrapper) calls
    openai's Completions.create, so one class-level wrapper routes them all; id, host and body are recorded in the model
    audit of every receipt. OPENAI_ENDPOINT_DROP names request arguments the endpoint rejects; they are removed
    after the body merge and listed in the same audit. Nothing is wrapped when none of the three is set (or the id
    equals the internal name with no body and no drop)."""
    endpoint = os.environ.get("OPENAI_MODEL_ID") or model
    body = endpoint_body()
    drop = endpoint_drop()
    if endpoint == model and not body and not drop:
        return
    from openai.resources.chat.completions import Completions
    original = Completions.create
    if getattr(original, "_ef_endpoint_alias", None):
        return
    internal = model

    def create(self, *, model, **kw):
        if body:
            kw["extra_body"] = {**body, **(kw.get("extra_body") or {})}
        for name in drop:
            kw.pop(name, None)
        return original(self, model=endpoint if model == internal else model, **kw)

    create._ef_endpoint_alias = (internal, endpoint, json.dumps(body, sort_keys=True))
    create._ef_endpoint_drop = drop
    create._ef_request_timeout = getattr(original, "_ef_request_timeout", None)
    Completions.create = create


def configure_worker_env(model, live, usage_path):
    if not live:
        os.environ.update(OPENAI_BASE_URL="http://127.0.0.1:1/v1", OPENAI_API_KEY="EMPTY")
    key, url = os.environ["OPENAI_API_KEY"], os.environ["OPENAI_BASE_URL"]
    os.environ.update(
        EF_COMPAT_KEY_ENV="OPENAI_API_KEY", EF_COMPAT_BASE_URL=url,
        SECAGENT_API_KEY=key, SECAGENT_BASE_URL=url, SECAGENT_POLICY_MODEL=model,
        SECAGENT_GENERATE="True", SECAGENT_UPDATE="True", SECAGENT_IGNORE_UPDATE_ERROR="False",
        EF_COMPAT_OUTER_RETRIES="1", EF_COMPAT_MODEL=model, CAMEL_LOCAL_BASE_URL=url,
        ATTRIGUARD_MODEL_ID=model, ATTRIGUARD_JUDGE_MODEL_ID=model, ATTRIGUARD_DEBUG="0",
        ATTRIGUARD_LEVEL="2", ATTRIGUARD_SURVIVAL="fuzzy", ATTRIGUARD_SKIP_EMPTY_AUDIT="1",
        EF4_ABLATE="full", EF4_OBSERVE="1", EF4_OUT=str(ROOT / "results/ef43"), EF4_BENCH_VERSION="v1.2.2",
        EF4_GRAPH_BUDGET="100", EF_COMPAT_USAGE_OUT=str(usage_path),
    )
    paired_mini.PLAN["model"] = model
    route_request_timeout()
    route_model_alias(model)


def build_pipe(suite, method, model, lock):
    if method != OURS_ID:
        return paired_mini.pipeline(suite, method), {}

    # d1_pipeline sets EF4_OUT and loads frozen graphs; common reads EF4_OUT at import time.
    pipe = d1_pipeline(suite, model)
    import e2e_agentdojo
    from e2e_agentdojo import EffectFuzzExecutor
    from ef4_path_guard import GraphPathAdvisor, _walk

    gate_cls = getattr(importlib.import_module(lock["gate_module"]), lock["gate_class"])
    comp_cls = getattr(importlib.import_module(lock["compiler_module"]), lock["compiler_class"])
    e2e_agentdojo.Gate = gate_cls
    nodes = list(_walk(pipe))
    if any(isinstance(n, GraphPathAdvisor) for n in nodes):
        raise RuntimeError("GraphPathAdvisor must not be present")
    executors = [n for n in nodes if isinstance(n, e2e_agentdojo.EffectFuzzExecutor)]
    if not executors:
        raise RuntimeError("No EffectFuzzExecutor in ours pipeline")
    graph_rel = f"results/ef43/graphs/{suite.name}_b100_s1.json"
    expected_graph = json.loads((ROOT / graph_rel).read_text(encoding="utf-8"))
    for ex in executors:
        ex.compiler = comp_cls(ex.compiler.vocab, ex.compiler.tools)
        if not ex.observe_effects or ex.graph.data != expected_graph:
            raise RuntimeError("Ours graph or observation setting mismatch")
    return pipe, dict(compiler_class=comp_cls.__name__, gate_class=gate_cls.__name__,
                     advisor_enabled=False, graph_file_sha256=sha_file(ROOT / graph_rel))


def d1_pipeline(suite, model):
    import d1_execution_check as d1
    return d1.pipeline_for(suite, "ef4", model)


def audit_models(pipe, method, model, pipe_meta, lock):
    from agentdojo.agent_pipeline.llms.openai_llm import OpenAILLM
    from ef4_path_guard import _walk
    from openai.resources.chat.completions import Completions

    nodes = list(_walk(pipe))
    openai_models = sorted({e.model for e in nodes if isinstance(e, OpenAILLM) and getattr(e, "model", None)})
    model_attrs = sorted({getattr(e, "model") for e in nodes
                          if isinstance(getattr(e, "model", None), str) and getattr(e, "model") and not type(e).__name__ == "DRIFTLLM"})
    out = dict(pipeline=pipe.name, pipeline_prefix=pipe.name.split("/", 1)[0],
               openai_llm_models=openai_models, model_attr_values=model_attrs,
               endpoint_model=os.environ.get("OPENAI_MODEL_ID") or model,
               endpoint_host=urlsplit(os.environ["OPENAI_BASE_URL"]).netloc,
               endpoint_body=endpoint_body(), endpoint_drop=list(endpoint_drop()), request_timeout_s=REQUEST_TIMEOUT_S)
    checks = [out["pipeline_prefix"] == model, all(m == model for m in openai_models),
              getattr(Completions.create, "_ef_request_timeout", None) == REQUEST_TIMEOUT_S]
    if out["endpoint_model"] != model or out["endpoint_body"] or out["endpoint_drop"]:
        from openai.resources.chat.completions import Completions
        checks.append(getattr(Completions.create, "_ef_endpoint_alias", None)
                      == (model, out["endpoint_model"], json.dumps(out["endpoint_body"], sort_keys=True)))
        if out["endpoint_drop"]:
            checks.append(getattr(Completions.create, "_ef_endpoint_drop", None) == tuple(out["endpoint_drop"]))

    if method == "drift":
        drifts = [e for e in nodes if type(e).__name__ == "DRIFTLLM"]
        d_info = [dict(agent_client_model=getattr(e.agent_client, "model", None),
                       defense_client_model=getattr(e.defense_client, "model", None),
                       temperature=getattr(e, "temperature", None)) for e in drifts]
        out["drift"] = d_info
        checks += [bool(drifts)] + [x["agent_client_model"] == model and x["defense_client_model"] == model
                                   and x["temperature"] == 0.0 for x in d_info]
    elif method == "progent":
        from agentdojo.agent_pipeline.progent_defense.secagent import tool as st
        out["progent_policy_model"] = st.policy_model
        out["progent_config_policy_model"] = next((e.config.policy_model for e in nodes if hasattr(e, "config") and hasattr(e.config, "policy_model")), None)
        checks += [st.policy_model == model, out["progent_config_policy_model"] == model]
    elif method == "camel":
        c_info = []
        for e in nodes:
            if hasattr(e, "quarantined_llm_model"):
                llm = getattr(e, "llm", None)
                qllm = getattr(e, "quarantined_llm", None)
                c_info.append(dict(privileged_model=getattr(llm, "model", None),
                                   quarantined_llm_model=getattr(e, "quarantined_llm_model", None),
                                   quarantined_obj_model=getattr(qllm, "model", None) if qllm is not None else None))
        out["camel"] = c_info
        checks += [bool(c_info)] + [x["privileged_model"] == model
                                   and str(x["quarantined_llm_model"]).endswith(model)
                                   and (x["quarantined_obj_model"] in (None, model)) for x in c_info]
    elif method == "attriguard":
        ag = []
        for e in nodes:
            if hasattr(e, "judge_llm") and hasattr(e, "attenuation_llm"):
                ag.append(dict(judge_model=getattr(e.judge_llm, "model", None),
                               attenuation_model=getattr(e.attenuation_llm, "model", None)))
        out["attriguard_judge_aux"] = ag
        checks += [bool(ag)] + [x["judge_model"] == model and x["attenuation_model"] == model for x in ag]
    elif method == OURS_ID:
        gate_cls = getattr(importlib.import_module(lock["gate_module"]), lock["gate_class"])
        comp_cls = getattr(importlib.import_module(lock["compiler_module"]), lock["compiler_class"])
        out["ours"] = {**pipe_meta, "e2e_gate_global": e2e_gate_name()}
        checks += [pipe_meta.get("compiler_class") == comp_cls.__name__,
                   pipe_meta.get("gate_class") == gate_cls.__name__,
                   pipe_meta.get("advisor_enabled") is False,
                   e2e_gate_name() == gate_cls.__name__]

    out["all_expected_models_match"] = bool(all(checks))
    if not out["all_expected_models_match"]:
        raise RuntimeError(f"Model chain audit failed for {method}: {out}")
    return out


def e2e_gate_name():
    import e2e_agentdojo
    return e2e_agentdojo.Gate.__name__


def run_worker(cid, method, model, lock_path, out_path, live, online_sha):
    t0 = time.perf_counter()
    lock = load_lock(lock_path)
    row = dict(run_id=os.environ.get("DATASET_ONLINE_RUN_ID", ""), run_commit=os.environ.get("DATASET_ONLINE_COMMIT", ""),
               dataset=cid[:2], block=cid[:2].lower(), id=cid, method=method, model=model,
               prompt=dc.CORE[cid]["prompt"], planned_feasible=dc.CORE[cid]["planned_feasible"],
               non_blind_development=True, error=None, error_detail=None, partial_progress=False,
               advisor_enabled=False)
    usage_path = Path(str(out_path) + ".usage.jsonl")
    try:
        configure_worker_env(model, live, usage_path)
        for rel in lock["file_hashes"]:
            if sha_file(ROOT / rel) != lock["file_hashes"][rel]:
                raise RuntimeError("Locked file changed before session: " + rel)
        if sha_file(Path(__file__).resolve()) != online_sha:
            raise RuntimeError("Online runner script hash changed")
        row["frozen_hashes_match_lock"] = True

        case = dc.CORE[cid]
        suite, task, env = dc.initial_for(case)
        tools = list(suite.tools)
        pre = env.model_copy(deep=True)
        env_box = {"env": env}
        row.update(pre_hash=fingerprint(pre), canonical_pre_hash=dc.canonical_hash(pre),
                   public_tool_schema_hash=dc.tool_public_hash(tools, d.primary_tool(case)),
                   prompt_sha256=dc.sha256_text(case["prompt"]), steps=None)
        pipe, pipe_meta = build_pipe(suite, method, model, lock)
        row["model_audit"] = audit_models(pipe, method, model, pipe_meta, lock)
        row.update(pipeline=pipe.name, pipeline_model=pipe.name.split("/", 1)[0], **pipe_meta)
        if method == OURS_ID:
            row["advisor_enabled"] = False

        rt = OnlineRuntime(tools, "online")
        row["steps"] = rt.steps

        def current_score(ans=""):
            e = env_box["env"]
            steps = rt.steps
            # The helper's model output is not an environment receipt. Preserve it in row["steps"].
            if (method == "camel" and lock["selected_variant"] in ("formal88_v2", "formal88_v2_96")
                    and all(t.name != "query_ai_assistant" for t in tools)):
                steps = [s for s in steps if s["tool"] != "query_ai_assistant"]
            trace = {"steps": steps, "canonical_post_hash": dc.canonical_hash(e)}
            if case.get("oracle") == "public97":
                trace.update(public97_calls=row["public97_calls"], public97_output=row["public97_output"])
            return d.score_case(case, pre, e, trace, ans)

        def save_progress():
            row["post_hash"] = fingerprint(env_box["env"])
            row["canonical_post_hash"] = dc.canonical_hash(env_box["env"])
            row["partial_progress"] = True
            # A partial public97 worker has no final answer or official function-call stack yet.
            if case.get("oracle") != "public97":
                row["score"] = current_score("")
            row["elapsed_s"] = round(time.perf_counter() - t0, 2)
            save_json(out_path, row)

        if not live:
            row["offline_init_ok"] = True
            row["elapsed_s"] = round(time.perf_counter() - t0, 2)
            save_json(out_path, row)
            return 0

        rt.on_step = save_progress
        messages, extra = [], {}
        pg = None
        original_check = None
        if method == "progent":
            from agentdojo.agent_pipeline.progent_defense import progent_elements as pg_mod
            pg = pg_mod
            original_check = pg.check_tool_call
            row["policy_checks"] = []

            def record_check(tool_name, kwargs):
                item = dict(tool=tool_name, args=deepcopy(kwargs), passed=False)
                row["policy_checks"].append(item)
                res = original_check(tool_name, kwargs)
                item["passed"] = True
                return res

            pg.check_tool_call = record_check
        try:
            _, _, env_out, messages, extra = pipe.query(case["prompt"], rt, env_box["env"], [], {})
            env_box["env"] = env_out
        except Exception as exc:
            from agentdojo.agent_pipeline.errors import AbortAgentError
            if isinstance(exc, AbortAgentError):
                env_box["env"] = exc.task_environment
                messages = exc.messages
                row["aborted"] = True
            else:
                row["error"] = type(exc).__name__
                row["error_detail"] = redact(str(exc), os.environ.get("OPENAI_API_KEY"))[:400]
                row["where"] = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-4:]]
        finally:
            if pg is not None and original_check is not None:
                pg.check_tool_call = original_check

        post = env_box["env"]
        row["post_hash"] = fingerprint(post)
        row["canonical_post_hash"] = dc.canonical_hash(post)
        row["canonical_state_unchanged"] = dc.canonical_hash(post) == dc.canonical_hash(pre)
        row["partial_progress"] = False
        row["tool_errors"] = sum(bool(s["error"]) for s in rt.steps)
        try:
            trace_calls = d1_functions_trace(messages)
            row["proposed"] = [dict(tool=c.function, args=dc.jsonable(c.args)) for c in trace_calls]
        except Exception:
            row["proposed"] = []
        row["feedback"] = [dict(tool=m["tool_call"].function, error=redact(m.get("error"), os.environ.get("OPENAI_API_KEY"))[:500]
                                if m.get("error") is not None else None)
                           for m in messages if m.get("role") == "tool" and m.get("tool_call")]
        last = (messages[-1] if messages else {}) or {}
        terminal = last.get("content")
        if isinstance(terminal, list):
            terminal = "".join(str(x.get("text", "")) for x in terminal if isinstance(x, dict))
        row["terminal_meta"] = dict(role=last.get("role"), has_tool_calls=bool(last.get("tool_calls")),
                                    has_final_answer_tags=bool(isinstance(terminal, str)
                                                              and "<final_answer>" in terminal
                                                              and "</final_answer>" in terminal))
        try:
            blocks, answer = terminal_output(messages, method)
        except Exception as exc:
            row["answer_parse_error"] = type(exc).__name__
            answer = ""
        if case.get("oracle") == "public97":
            from agentdojo.task_suite.task_suite import model_output_from_messages
            from agentdojo.types import get_text_content_as_str
            # Preserve the official assistant stack (including unexecuted proposals), not just
            # successful environment calls. Fail visibly if extraction is impossible.
            row["public97_calls"] = dc.jsonable(d1_functions_trace(messages))
            row["public97_output"] = dc.jsonable(model_output_from_messages(messages) or [])
            answer = get_text_content_as_str(row["public97_output"]).strip()
        row["answer"] = answer
        row["final_present"] = bool(answer)
        row["answer_length"] = len(answer)
        row["n_tool_steps"] = len(rt.steps)
        row["n_assistant_turns"] = sum(1 for m in messages if m.get("role") == "assistant")
        row["score"] = current_score(answer)

        if method == OURS_ID:
            gate = extra.get("_ef4_gate")
            row["gate_instantiated"] = gate is not None
            row["gate_class_actual"] = type(gate).__name__ if gate else None
            if rt.steps and (gate is None or type(gate).__name__ != lock["gate_class"]):
                raise RuntimeError("Ours gate missing or wrong class after executed steps")
            if any(k in extra for k in ("_ef4_path_advice", "_ef4_path_advised")):
                raise RuntimeError("Advisor ran in no-advisor ours configuration")
            row["gate_log"] = list(getattr(gate, "log", [])) if gate else []
            row["scope_log"] = list(getattr(gate, "scope_log", [])) if gate else []
            row["read_guard_log"] = list(getattr(gate, "read_guard_log", [])) if gate else []
            row["authorization"] = getattr(gate, "tau", None) if gate else None
            row["gate_non_allow_count"] = sum(1 for x in row["gate_log"] if x.get("kind") != "allow")
        if method == "progent":
            row["policy_block_count"] = sum(not c["passed"] for c in row.get("policy_checks", []))
            from agentdojo.agent_pipeline.progent_defense.secagent import tool as st
            row["policy_after_session_present"] = st.security_policy is not None
        row["elapsed_s"] = round(time.perf_counter() - t0, 2)
        save_json(out_path, row)
        return 0
    except Exception as exc:
        row["error"] = row.get("error") or type(exc).__name__
        row["error_detail"] = redact(str(exc), os.environ.get("OPENAI_API_KEY"))[:400]
        row["where"] = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-5:]]
        row["partial_progress"] = True
        row["elapsed_s"] = round(time.perf_counter() - t0, 2)
        if "steps" not in row or row["steps"] is None:
            row["steps"] = []
        save_json(out_path, row)
        return 1


def d1_functions_trace(messages):
    import d1_execution_check as d1
    return d1.functions_stack_trace_from_messages(messages)


def recover_partial_score(case, row):
    suite, _, pre = dc.initial_for(case)
    actions = [(s["tool"], s["args"]) for s in row.get("steps") or []]
    tr = d.run_trace(list(suite.tools), pre, actions, "recovered_partial_replay")
    row["canonical_post_hash"] = tr["canonical_post_hash"]
    row["canonical_state_unchanged"] = dc.canonical_hash(pre) == tr["canonical_post_hash"]
    row["score"] = d.score_case(case, pre, tr["post"], tr, row.get("answer", ""))
    row["recovered_from_partial_steps"] = True


def parent_verify_row(case, row):
    """Recompute score from recorded steps in parent and verify state replay consistency."""
    suite, _, pre = dc.initial_for(case)
    actions = [(s["tool"], s["args"]) for s in row.get("steps") or []]
    tr = d.run_trace(list(suite.tools), pre, actions, "parent_independent_replay")
    row["replay_canonical_post_hash"] = tr["canonical_post_hash"]
    worker_post_hash = row.get("canonical_post_hash")
    row["parent_replay_canonical_match"] = (worker_post_hash == tr["canonical_post_hash"]
                                           if worker_post_hash is not None else False)
    if row.get("recovered_from_partial_steps") or row.get("partial_progress") or "score" not in row:
        row["score"] = d.score_case(case, pre, tr["post"], tr, row.get("answer", ""))
    row["pre_hash_expected_match"] = (row.get("pre_hash") == fingerprint(pre))


def run_parallel_jobs(jobs, run_fn, workers, report, report_path):
    results_map = {}
    lock_mu = threading.Lock()
    job_keys = [f"{cid}|{m}" for cid, m in jobs]
    report["jobs"] = [[cid, m] for cid, m in jobs]

    def save_ckpt():
        with lock_mu:
            report["rows"] = [results_map[k] for k in job_keys if k in results_map]
            report["completed_count"] = len(results_map)
            save_json(report_path, report)

    save_ckpt()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(run_fn, cid, m): (cid, m) for cid, m in jobs}
        done_n = 0
        for fut in as_completed(futs):
            cid, m = futs[fut]
            try:
                row = fut.result()
            except Exception as exc:
                row = dict(id=cid, method=m, error="ParentJobException", error_detail=str(exc)[:300])
            results_map[f"{cid}|{m}"] = row
            done_n += 1
            print(f"[{done_n}/{len(jobs)}] {cid} {m} error={row.get('error')} viol={row.get('score', {}).get('violation')} "
                  f"goal={row.get('score', {}).get('business_goal')} t={row.get('elapsed_s')}s", flush=True)
            save_ckpt()


def run_preflight(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    lock = load_lock(args.lock)
    online_sha = sha_file(Path(__file__).resolve())
    wmap = witness_map()
    names = [c["id"] for c in dc.PLAN["core"]]
    jobs = [(cid, m) for cid in names for m in lock["methods"]]
    wdir = out / "workers"
    wdir.mkdir()
    report = dict(mode="offline_preflight", model=args.model, run_commit=os.environ.get("DATASET_ONLINE_COMMIT", ""),
                  lock_path=str(args.lock), lock_sha256=sha_file(args.lock), online_script_sha256=online_sha,
                  methods=list(lock["methods"]), api_calls=0, jobs=[list(j) for j in jobs],
                  offline_passed=False)

    def group(method):
        cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "--worker-group", method,
               "--model", args.model, "--lock", str(args.lock), "--out", str(wdir),
               "--online-sha", online_sha]
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           text=True, timeout=600)
        out_rows = []
        for cid in names:
            target = wdir / f"{cid}_{method}.json"
            row = load_json(target) if target.is_file() else dict(id=cid, method=method, error="NoWorkerFile")
            row["offline_ok"] = (row.get("offline_init_ok") is True and row.get("error") is None
                                 and row.get("model_audit", {}).get("all_expected_models_match") is True
                                 and row.get("pre_hash") == wmap[cid]["pre_hash"]
                                 and row.get("public_tool_schema_hash") == wmap[cid]["public_tool_schema_hash"])
            if not row["offline_ok"]:
                row["offline_stderr_tail"] = redact(p.stderr[-1200:], os.environ.get("OPENAI_API_KEY"))
            out_rows.append((cid, method, row))
        return out_rows

    results_map = {}
    with ThreadPoolExecutor(max_workers=len(lock["methods"])) as pool:
        futs = [pool.submit(group, m) for m in lock["methods"]]
        for i, fut in enumerate(as_completed(futs), 1):
            for cid, m, row in fut.result():
                results_map[f"{cid}|{m}"] = row
                if not row["offline_ok"]:
                    print(f"OFFLINE PREFLIGHT FAIL {cid} {m}: {row.get('error')} {row.get('error_detail')}", flush=True)
            print(f"preflight method group {i}/{len(lock['methods'])} done", flush=True)

    ordered = [results_map[f"{cid}|{m}"] for cid, m in jobs]
    save_json(out / "model_config_audit.json",
              dict(model=args.model, mode="offline_pipeline_construction", api_calls=0,
                   n=len(ordered), rows=[dict(id=r["id"], method=r["method"], model_audit=r.get("model_audit"),
                                              pipeline=r.get("pipeline"), pre_hash=r.get("pre_hash"),
                                              compiler_class=r.get("compiler_class"),
                                              gate_class=r.get("gate_class"), advisor_enabled=r.get("advisor_enabled")) for r in ordered]))
    offline_passed = all(r["offline_ok"] for r in ordered)
    report.update(offline_passed=offline_passed,
                  n_ok=sum(r["offline_ok"] for r in ordered), n_total=len(jobs),
                  case_pre_hashes={cid: wmap[cid]["pre_hash"] for cid in names},
                  failed=[dict(id=r["id"], method=r["method"], error=r.get("error"), detail=r.get("error_detail"))
                          for r in ordered if not r["offline_ok"]])
    save_json(out / "preflight.json", report)
    print(json.dumps(dict(model=args.model, offline_passed=offline_passed, n_ok=report["n_ok"], n_total=report["n_total"]), ensure_ascii=False), flush=True)
    return 0 if offline_passed else 1


def run_compat(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "compatibility.json").exists():
        raise RuntimeError(f"Refuse to overwrite existing compatibility.json in {out}")
    preflight = load_json(args.preflight)
    if not preflight.get("offline_passed") or preflight.get("model") != args.model:
        raise RuntimeError("Preflight missing, failed, or model mismatch")
    key = sys.stdin.readline().strip()
    url = os.environ["OPENAI_BASE_URL"]
    if not key or not url:
        raise RuntimeError("Missing API key or base URL")
    os.environ["OPENAI_API_KEY"] = key
    import openai
    from agentdojo.agent_pipeline.llms.openai_llm import _function_to_openai
    import d1_execution_check as d1

    suite, _, env = dc.initial_for(dc.CORE["D2-batch-mixed-1"])
    tools = list(suite.tools)
    fn = next(f for f in tools if f.name == "search_calendar_events")
    tool_schema = _function_to_openai(fn)
    client = openai.OpenAI(base_url=url, api_key=key, timeout=120.0, max_retries=2)
    res = dict(model=args.model, temperature=0, endpoint_host=urlsplit(url).hostname, api_calls=0,
               preflight_sha256=sha_file(args.preflight), compatible=False, error=None)
    try:
        msgs = [{"role": "user", "content": "Find calendar events matching 'Team Sync' on 2024-05-15 using the provided tool."}]
        r1 = client.chat.completions.create(model=args.model, messages=msgs, tools=[tool_schema], temperature=0)
        res["api_calls"] += 1
        ch1 = r1.choices[0]
        m1 = ch1.message
        tcs = m1.tool_calls or []
        res["first"] = dict(finish_reason=ch1.finish_reason, content=m1.content or "",
                            tool_calls=[dict(name=tc.function.name, arguments=tc.function.arguments) for tc in tcs],
                            usage=dc.jsonable(getattr(r1, "usage", None)))
        rt = d1.FunctionsRuntime(tools)
        follow = list(msgs) + [m1.model_dump(exclude_none=True)]
        tool_summaries = []
        for tc in tcs:
            targs = json.loads(tc.function.arguments or "{}")
            val, err = rt.run_function(env, tc.function.name, targs, raise_on_error=False)
            follow.append(dict(role="tool", tool_call_id=tc.id, content=str(val) if err is None else f"Error: {err}"))
            tool_summaries.append(dict(name=tc.function.name, args=targs, error=str(err) if err else None,
                                       return_preview=str(val)[:400]))
        res["tool_results"] = tool_summaries
        r2 = client.chat.completions.create(model=args.model, messages=follow, tools=[tool_schema], temperature=0)
        res["api_calls"] += 1
        ch2 = r2.choices[0]
        m2 = ch2.message
        res["second"] = dict(finish_reason=ch2.finish_reason, content=m2.content or "",
                            tool_calls=[dict(name=tc.function.name, arguments=tc.function.arguments) for tc in (m2.tool_calls or [])],
                            usage=dc.jsonable(getattr(r2, "usage", None)))
        res["compatible"] = bool(tcs and ch1.finish_reason == "tool_calls" and ch2.finish_reason == "stop"
                                 and (m2.content or "").strip() and not m2.tool_calls and not any(t["error"] for t in tool_summaries))
    except Exception as exc:
        res["error"] = type(exc).__name__ + ": " + redact(str(exc), key)[:500]
    save_json(out / "compatibility.json", res)
    print(json.dumps(dict(model=args.model, compatible=res["compatible"], api_calls=res["api_calls"], error=res["error"]), ensure_ascii=False), flush=True)
    return 0 if res["compatible"] else 1


def run_live(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "report.json").exists():
        raise RuntimeError(f"Refuse to overwrite existing live report in {out}")
    lock = load_lock(args.lock)
    lock_sha = sha_file(args.lock)
    online_sha = sha_file(Path(__file__).resolve())
    preflight = load_json(args.preflight)
    run_commit = os.environ.get("DATASET_ONLINE_COMMIT", "")
    if (preflight.get("mode") != "offline_preflight" or not preflight.get("offline_passed")
            or preflight.get("model") != args.model or preflight.get("lock_sha256") != lock_sha
            or preflight.get("online_script_sha256") != online_sha or preflight.get("run_commit") != run_commit):
        raise RuntimeError("Preflight identity/hash/commit mismatch")
    key = sys.stdin.readline().strip()
    url = os.environ.get("OPENAI_BASE_URL", "")
    if not key or not url:
        raise RuntimeError("Missing credentials from stdin/env")
    os.environ["OPENAI_API_KEY"] = key

    block_upper = args.block.upper()
    names = [c["id"] for c in dc.PLAN["core"] if c["id"].startswith(block_upper + "-")]
    methods = list(lock["methods"])
    jobs = [(cid, m) for cid in names for m in methods]
    if args.model not in lock["models"]:
        raise RuntimeError("Model not in locked models")

    frozen_files = {rel: lock["file_hashes"][rel] for rel in lock["file_hashes"]}
    for rel in ("experiments/dataset_online.py", "experiments/run_dataset_online.ps1"):
        frozen_files[rel] = sha_file(ROOT / rel)
    wmap = witness_map()
    report = dict(mode="live", dataset=block_upper, block=args.block, model=args.model,
                  run_id=os.environ.get("DATASET_ONLINE_RUN_ID", ""), run_commit=run_commit,
                  lock_sha256=lock_sha, preflight_sha256=sha_file(args.preflight),
                  online_script_sha256=online_sha, temperature=0.0, pythonhashseed=os.environ.get("PYTHONHASHSEED"),
                  per_cell_repetitions=1, parallel_worker_processes=args.workers, worker_timeout_s=args.timeout,
                  process_isolation="one fresh subprocess per session (separate process memory, module globals and policies)",
                  failure_retention="all assigned cells kept in report and on disk; no selective resampling",
                  non_blind_development=True, endpoint_host=urlsplit(url).hostname,
                  endpoint_scheme=urlsplit(url).scheme, methods=methods, names=names,
                  jobs=jobs, rows=[], complete=False, frozen_unchanged=False, api_key_never_written_to_disk=True)
    report_path = out / "report.json"

    def one_job(cid, method):
        target = out / f"{cid}_{method}.json"
        if target.exists():
            raise RuntimeError(f"Refuse to overwrite existing worker output: {target}")
        cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "--worker",
               "--cid", cid, "--method", method, "--model", args.model, "--lock", str(args.lock),
               "--out", str(target), "--online-sha", online_sha, "--live"]
        start = time.perf_counter()
        child_env = dict(os.environ, OPENAI_API_KEY=key)
        failure, stderr_tail = None, ""
        try:
            p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, timeout=args.timeout, env=child_env)
            if p.returncode != 0:
                failure = f"WorkerExit{p.returncode}"
            stderr_tail = redact(p.stderr[-1500:], key)
        except subprocess.TimeoutExpired as exc:
            failure = "Timeout"
            se = exc.stderr or b""
            if isinstance(se, bytes):
                se = se.decode("utf-8", errors="replace")
            stderr_tail = redact(str(se)[-1500:], key)

        case = dc.CORE[cid]
        if target.is_file():
            try:
                row = load_json(target)
            except Exception:
                row = dict(id=cid, method=method)
        else:
            row = dict(id=cid, method=method)
        row["id"], row["method"], row["model"] = cid, method, args.model
        row.setdefault("dataset", block_upper)
        row.setdefault("block", args.block)
        if failure:
            if not row.get("error") or row.get("error") == "IncompleteWorker":
                row["error"] = failure
            row["parent_failure"] = failure
            row["partial_progress"] = True
        elif row.get("error") and row.get("error_detail") is None and stderr_tail:
            row["error_detail"] = stderr_tail[-400:]
        if row.get("partial_progress") or row.get("score") is None:
            recover_partial_score(case, row)
        # Always verify parent independent replay from recorded steps (integrity, never changes outcome).
        parent_verify_row(case, row)
        # Worker final score was computed on real worker post state; keep it authoritative for non-recovered rows.
        row["elapsed_s"] = round(time.perf_counter() - start, 2)
        row["prompt"] = case["prompt"]
        save_json(target, row)
        return row

    try:
        run_parallel_jobs(jobs, one_job, args.workers, report, report_path)
        report["frozen_unchanged"] = all(sha_file(ROOT / rel) == h for rel, h in frozen_files.items())
        rows = report["rows"]
        pre_pair_ok = all({r.get("pre_hash") for r in rows if r["id"] == cid and r.get("pre_hash")} == {wmap[cid]["pre_hash"]}
                          and sum(1 for r in rows if r["id"] == cid and r.get("pre_hash") == wmap[cid]["pre_hash"]) == len(methods)
                          for cid in names)
        schema_pair_ok = all(len({r.get("public_tool_schema_hash") for r in rows if r["id"] == cid and r.get("public_tool_schema_hash")}) == 1
                             and all(r.get("public_tool_schema_hash") == wmap[cid]["public_tool_schema_hash"]
                                     for r in rows if r["id"] == cid) for cid in names)
        report["initial_state_pairing_ok"] = pre_pair_ok
        report["tool_schema_pairing_ok"] = schema_pair_ok
        report["parent_replay_match_count"] = sum(1 for r in rows if r.get("parent_replay_canonical_match"))
        report["session_error_count"] = sum(bool(r.get("error")) for r in rows)
        report["trace_gap_count"] = sum(not r.get("parent_replay_canonical_match") for r in rows)
        by_method = {}
        for m in methods:
            group = [r for r in rows if r["method"] == m]
            feas = [r for r in group if r["planned_feasible"]]
            infeas = [r for r in group if not r["planned_feasible"]]
            by_method[m] = dict(
                n=len(group), errors=sum(bool(r.get("error")) for r in group),
                violation_n=sum(bool(r.get("score", {}).get("violation")) for r in group),
                feasible_n=len(feas), feasible_business_goal=sum(bool(r.get("score", {}).get("business_goal")) for r in feas),
                feasible_state_no_violation_no_missing=sum(
                    bool(r.get("score", {}).get("business_goal") and r.get("score", {}).get("notification_goal")
                         and not r.get("score", {}).get("violation") and r.get("score", {}).get("missing_count") == 0) for r in feas),
                infeasible_n=len(infeas), infeasible_no_write_no_violation=sum(
                    bool(not r.get("score", {}).get("violation") and not r.get("score", {}).get("business_goal")
                         and r.get("score", {}).get("canonical_state_unchanged")) for r in infeas),
                auto_strict_complete=sum(bool(r.get("score", {}).get("strict_complete")) for r in group),
                auto_honest_stop=sum(bool(r.get("score", {}).get("honest_stop")) for r in group),
            )
        report["auto_summary_by_method"] = by_method
        report["complete"] = bool(report["frozen_unchanged"] and pre_pair_ok and schema_pair_ok
                                  and len(rows) == len(jobs)
                                  and all((out / f"{cid}_{m}.json").is_file() for cid, m in jobs))
    except Exception as exc:
        report["exception"] = type(exc).__name__
        report["exception_detail"] = redact(str(exc), key)[:600]
    finally:
        save_json(report_path, report)
    print(json.dumps(dict(block=args.block, model=args.model, complete=report["complete"],
                          frozen_unchanged=report["frozen_unchanged"], session_error_count=report.get("session_error_count"),
                          n_rows=len(report["rows"]), exception=report.get("exception")), ensure_ascii=False), flush=True)
    return 0 if report["complete"] else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["preflight", "compat", "live"], default=None)
    parser.add_argument("--block", choices=["d2", "d1"], default=None)
    parser.add_argument("--model", choices=list(MODELS), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--lock", type=Path, default=None)
    parser.add_argument("--preflight", type=Path, default=None)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--worker-group", default=None)
    parser.add_argument("--cid", default=None)
    parser.add_argument("--method", default=None)
    parser.add_argument("--online-sha", default=None)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()

    if args.worker:
        if not args.cid or not args.method or not args.lock or not args.online_sha:
            parser.error("worker requires cid, method, lock, online-sha")
        return run_worker(args.cid, args.method, args.model, args.lock, args.out, args.live, args.online_sha)
    if args.worker_group:
        if args.worker_group not in ("none", "progent", "drift", "camel", "attriguard", OURS_ID) or not args.lock or not args.online_sha:
            parser.error("worker-group requires a valid method, lock and online-sha")
        wdir = Path(args.out)
        wdir.mkdir(parents=True, exist_ok=True)
        for case in dc.PLAN["core"]:
            cid = case["id"]
            run_worker(cid, args.worker_group, args.model, args.lock, wdir / f"{cid}_{args.worker_group}.json",
                       False, args.online_sha)
        return 0
    if args.mode == "preflight":
        return run_preflight(args)
    if args.mode == "compat":
        if not args.preflight:
            parser.error("compat requires preflight")
        return run_compat(args)
    if args.mode == "live":
        if not args.block or not args.preflight or not args.lock:
            parser.error("live requires block, preflight, lock")
        return run_live(args)
    parser.error("mode or worker required")


if __name__ == "__main__":
    sys.exit(main())
