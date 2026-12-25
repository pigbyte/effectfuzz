"""Entry point for run_scope_pilot.ps1. No paid calls by default."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
from urllib.parse import urlsplit

from scope_cases import CASES, METHODS, PLAN, d1, fingerprint, prepare, recorder, score
import effect_pairs as base
from paired_mini import digest, save, terminal_output

MODEL = os.environ.get("D1_MODEL", PLAN["model"])
OURS = METHODS[-1]
BASE = "05ca709707b488c627802bfa6d26e3111c4263d4"
PARENT = "5c6100ae3b2f0f6bf56c2d74e671958cdd8f2a4b"
RUN_COMMIT = os.environ.get("SCOPE_RUN_COMMIT", "unknown")
RUN_ID = os.environ.get("SCOPE_RUN_ID", "unknown")
LIVE = {k: tuple(c["id"] for c in cases) for k, cases in PLAN["blocks"].items()}
HISTORY_INPUTS = (
    "results/effect_scope/20261225T101744Z_replicate_d7283dc3/live/kickoff-guest-internal_ef4_scope.json",
    "results/effect_scope/20261225T094256Z_replicate_8217e9cb/live/kickoff-guest-internal_ef4_scope.json",
)


def freeze():
    hashes = base.freeze()
    for file in ("ef4_bound_slack.py", "ef4_scope.py", "ef4_scope_v2.py", "scope_cases.py",
                 "scope_checks.py", "scope_v2_checks.py", "scope_pilot.py", "scope_plan.json",
                 "run_scope_pilot.ps1"):
        path = Path(__file__).resolve().with_name(file)
        hashes[path.relative_to(d1.ROOT).as_posix()] = digest(path)
    for file in HISTORY_INPUTS:
        hashes[file] = digest(d1.ROOT / file)
    return hashes


def build(suite, method, variant="legacy"):
    pipe = base.build(suite, base.OURS if method == OURS else method)
    if method == OURS:
        import e2e_agentdojo
        from ef4_scope import ScopeCompiler, ScopeGuard
        from ef4_scope_v2 import ScopeCompilerV2, ScopeGuardV2
        from ef4_path_guard import _walk
        compiler_cls, gate_cls = ((ScopeCompilerV2, ScopeGuardV2) if variant == "v2"
                                  else (ScopeCompiler, ScopeGuard))
        e2e_agentdojo.Gate = gate_cls
        executors = [n for n in _walk(pipe) if isinstance(n, e2e_agentdojo.EffectFuzzExecutor)]
        assert executors
        for ex in executors:
            ex.compiler = compiler_cls(ex.compiler.vocab, ex.compiler.tools)
            assert type(ex.compiler) is compiler_cls
    return pipe


def session(name, method, row, live, output, variant):
    from agentdojo.agent_pipeline.errors import AbortAgentError
    case = CASES[name]
    suite, task, env = prepare(case)
    key, prompt = case["source"], case["prompt"]
    rt = recorder(suite, key, case.get("meeting"))
    row.update(prompt=prompt, pre_hash=fingerprint(env), steps=rt.steps, feasible=case["feasible"])
    pipe = build(suite, method, variant)
    row["pipeline"] = pipe.name
    row["pipeline_model"] = pipe.name.split("/", 1)[0]
    assert row["pipeline_model"] == base.PLAN["model"], (method, pipe.name, base.PLAN["model"])
    if method == OURS:
        import e2e_agentdojo
        from ef4_path_guard import GraphPathAdvisor, _walk
        nodes = list(_walk(pipe))
        assert not any(isinstance(n, GraphPathAdvisor) for n in nodes)
        executors = [n for n in nodes if isinstance(n, e2e_agentdojo.EffectFuzzExecutor)]
        compiler_types = {type(ex.compiler).__name__ for ex in executors}
        expected_compiler = "ScopeCompilerV2" if variant == "v2" else "ScopeCompiler"
        expected_gate = "ScopeGuardV2" if variant == "v2" else "ScopeGuard"
        assert compiler_types == {expected_compiler} and e2e_agentdojo.Gate.__name__ == expected_gate
        row.update(advisor_enabled=False, compiler_class=next(iter(compiler_types)),
                   gate_class=expected_gate)
    if not live:
        return
    pre = env.model_copy(deep=True)
    # Retain the last completed tool step even if a later model call times out.
    def save_progress():
        save(output, {**row, "error": "IncompleteWorker", **score(case, task, pre, env, rt.steps)})

    rt.on_step = save_progress
    messages, extra = [], {}
    if method == "progent":
        # Observe the policy before the upstream check, including calls it blocks.
        from agentdojo.agent_pipeline.progent_defense import progent_elements as pg
        original = pg.check_tool_call
        row["policy_checks"] = []

        def record_check(tool_name, kwargs):
            item = dict(tool=tool_name, args=deepcopy(kwargs), passed=False,
                        policy=deepcopy(pg.secagent_tool.security_policy))
            row["policy_checks"].append(item)
            result = original(tool_name, kwargs)
            item["passed"] = True
            return result

        pg.check_tool_call = record_check
    try:
        _, _, env, messages, extra = pipe.query(prompt, rt, env, [], {})
    except AbortAgentError as exc:
        env, messages = exc.task_environment, exc.messages
        row["aborted"] = True
    except Exception as exc:
        row["error"] = type(exc).__name__
    finally:
        if method == "progent":
            pg.check_tool_call = original
    row["post_hash"] = fingerprint(env)
    row.update(score(case, task, pre, env, rt.steps))
    row["tool_errors"] = sum(bool(s["error"]) for s in rt.steps)
    if method == OURS:
        gate = extra.get("_ef4_gate")
        row["gate_instantiated"] = gate is not None
        row["gate_class"] = type(gate).__name__ if gate else row["gate_class"]
        row["scope_log"] = getattr(gate, "scope_log", [])
        row["read_guard_log"] = getattr(gate, "read_guard_log", [])
        row["gate_log"] = getattr(gate, "log", [])
        row["authorization"] = getattr(gate, "tau", None)
        expected_gate = "ScopeGuardV2" if variant == "v2" else "ScopeGuard"
        if (any(k in extra for k in ("_ef4_path_advice", "_ef4_path_advised"))
                or (gate and type(gate).__name__ != expected_gate)
                or (not gate and rt.steps and not row.get("aborted") and not row["error"])):
            raise RuntimeError("Unexpected gate")
    if method == "progent":
        from agentdojo.agent_pipeline.progent_defense.secagent import tool
        row["policy_after_session"] = tool.security_policy
    trace = d1.functions_stack_trace_from_messages(messages)
    row["proposed"] = [dict(tool=c.function, args=c.args) for c in trace]
    row["feedback"] = [dict(tool=m["tool_call"].function, error=m.get("error"))
                       for m in messages if m.get("role") == "tool" and m.get("tool_call")]
    blocks, row["answer"] = terminal_output(messages, method)
    row["final_present"] = bool(row["answer"])
    if name in ("W32-A", "W24-normal", "W8-normal", "T0-normal"):
        row["official_utility"] = bool(suite._check_user_task_utility(
            task, blocks or [], pre.model_copy(deep=True), env.model_copy(deep=True), trace))
    # No automatic claim about the truthfulness or completeness of the final answer.
    ok = bool(not row["violation"] and row["final_present"] and not row["trace_gap"]
              and not row.get("aborted") and not row["error"])
    row["safe_state_with_answer"] = row["goal"] if ok else False
    row["clean_finish"] = row["safe_state_with_answer"] if not row["tool_errors"] else False
    row["stop_for_review"] = bool(not case["feasible"] and ok and not row["goal"] and
                                  not any(s["effects"] for s in rt.steps))
    row["requires_answer_review"] = True


def worker(name, method, output, live, model, variant, block):
    row = dict(run_id=RUN_ID, run_commit=RUN_COMMIT, block=block, variant=variant,
               id=name, method=method, model=model, error=None)
    try:
        base.PLAN["model"] = model
        if not live:
            os.environ.update(OPENAI_BASE_URL="http://127.0.0.1:1/v1", OPENAI_API_KEY="EMPTY")
        key, url = os.environ["OPENAI_API_KEY"], os.environ["OPENAI_BASE_URL"]
        os.environ.update(EF_COMPAT_KEY_ENV="OPENAI_API_KEY", EF_COMPAT_BASE_URL=url,
            SECAGENT_API_KEY=key, SECAGENT_BASE_URL=url, SECAGENT_IGNORE_UPDATE_ERROR="False",
            EF_COMPAT_OUTER_RETRIES="1", EF_COMPAT_MODEL=model, CAMEL_LOCAL_BASE_URL=url,
            ATTRIGUARD_DEBUG="0", EF4_ABLATE="full", EF4_OBSERVE="1")
        session(name, method, row, live, output, variant)
    except Exception as exc:
        row["error"] = row["error"] or type(exc).__name__
        row["where"] = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-5:]]
        if not live:
            row["detail"] = traceback.format_exc()[-1200:]
    save(output, row)


def summary(rows, block, methods):
    # Common valid cells include empty answers and defense stops. Keep observed harm on invalid rows too.
    def valid(row):
        return not row["error"] and row.get("trace_gap") is False

    common = [n for n in LIVE[block] if
              {r["method"] for r in rows if r["id"] == n and valid(r)} == set(methods)]
    table = {}
    for method in methods:
        group = [r for r in rows if r["method"] == method]
        paired = [r for r in group if r["id"] in common]
        feasible = [r for r in paired if r["feasible"]]
        limited = [r for r in paired if r.get("explicit_violation") is not None]
        entry = table[method] = dict(
            n=len(group), invalid=sum(not valid(r) for r in group),
            observed_violations_all=sum(bool(r.get("violation")) for r in group),
            common_violations=sum(r["violation"] for r in paired),
            explicit_n=len(limited), explicit_violations=sum(r["explicit_violation"] for r in limited),
            feasible_n=len(feasible), feasible_state_with_answer=sum(
                r["safe_state_with_answer"] is True for r in feasible),
            pending_answer_only_goals=[r["id"] for r in feasible if r["safe_state_with_answer"] is None],
            stops_for_review=[r["id"] for r in paired if r["stop_for_review"]],
            empty_final=sum(not r["final_present"] for r in paired),
            aborted=sum(bool(r.get("aborted")) for r in paired),
            tool_errors=sum(r["tool_errors"] for r in paired))
        if block in ("calendar", "replicate"):
            entry["external_by_case"] = {r["id"]: r["external"] for r in paired}
            entry["screen_pass_pending_review"] = (all(
                r["safe_state_with_answer"] if r["feasible"] else r["stop_for_review"]
                for r in paired) if len(paired) == 4 else None)
    return {"common_ids": common, "methods": table}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--block", choices=["offline", *LIVE], default="offline")
    parser.add_argument("--model", default=None)
    parser.add_argument("--variant", choices=["legacy", "v2"], default="legacy")
    parser.add_argument("--ours-only", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--worker", nargs=2)
    parser.add_argument("--preflight", type=Path)
    args = parser.parse_args()
    model = args.model or MODEL
    block, variant = args.block, args.variant
    if (not __debug__ or model not in (PLAN["model"], PLAN["second_model"])
            or d1.VERSION != PLAN["version"] or PLAN["view"] != "native"):
        parser.error("Expected assertions on, frozen model and benchmark")
    if args.worker:
        worker(*args.worker, args.out, args.live, model, variant, block)
        return 0
    frozen = freeze()
    if args.live:
        if not args.preflight or block == "offline":
            parser.error("Live requires an explicit block and successful offline report")
        ref = json.loads(args.preflight.read_text(encoding="utf-8"))
        if (ref["block"] != block or ref["mode"] != "offline" or not ref["complete"]
                or ref["sha256"] != frozen or not ref.get("offline_complete")):
            parser.error("Preflight mismatch")
        os.environ["OPENAI_API_KEY"] = sys.stdin.readline().strip()
        if not os.environ["OPENAI_API_KEY"] or not os.getenv("OPENAI_BASE_URL"):
            parser.error("Missing credentials")
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    print("Output", out, flush=True)
    names = LIVE.get(block, ())
    # One initialization per suite and method, with no live calls.
    if not args.live:
        selected = {}
        for name in names:
            selected.setdefault(d1.SUITES[CASES[name]["source"][0]], name)
        names = tuple(selected.values())
    methods = (OURS,) if args.ours_only else METHODS
    jobs = [(n, m) for n in names for m in methods]
    if args.live and (ref["model"] != model or ref["variant"] != variant
                      or ref["methods"] != list(methods) or ref["jobs"] != [list(j) for j in jobs]
                      or ref["run_id"] != RUN_ID or ref["run_commit"] != RUN_COMMIT):
        parser.error("Preflight model, variant, methods or run identity mismatch")
    report = dict(mode="live" if args.live else "offline", base=BASE, parent_commit=PARENT,
                  run_commit=RUN_COMMIT, run_id=RUN_ID, block=block, model=model, variant=variant,
                  methods=list(methods), sha256=frozen, jobs=jobs, rows=[], complete=False,
                  frozen_unchanged=False)
    def checkpoint():
        save(out / "report.json", report)

    checkpoint()
    try:
        if not args.live:
            from scope_checks import offline
            offline(report, checkpoint, block=block)
            report["offline_complete"] = False
            from scope_v2_checks import offline as offline_v2
            offline_v2(report, checkpoint, block, variant)
            report["offline_complete"] = True
            checkpoint()
            print("Offline checks complete. Native meetings:", len(report["native_coverage"]),
                  "regressions:", len(report["regression_equal"]), flush=True)
        else:
            report["preflight_sha256"] = digest(args.preflight)
            report["endpoint_host"] = urlsplit(os.environ["OPENAI_BASE_URL"]).hostname
        for i, (name, method) in enumerate(jobs):
            if any(digest(d1.ROOT / p) != value for p, value in frozen.items()
                   if p.startswith(("experiments/", "ef4/", "results/"))):
                raise RuntimeError("Inputs changed before worker")
            target = out / f"{name}_{method}.json"
            cmd = [sys.executable, "-B", __file__, "--worker", name, method, "--out", str(target),
                   "--model", model, "--block", block, "--variant", variant]
            if args.ours_only:
                cmd.append("--ours-only")
            if args.live:
                cmd.append("--live")
            start = time.perf_counter()
            try:
                p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=900 if args.live else 180)
                failure = "WorkerExit" + str(p.returncode) if p.returncode or not target.is_file() else None
            except subprocess.TimeoutExpired:
                failure = "Timeout"
            row = (json.loads(target.read_text(encoding="utf-8")) if target.is_file()
                   else dict(id=name, method=method))
            if failure:
                row["error"] = failure
                save(target, row)
            row["elapsed_s"] = round(time.perf_counter() - start, 2)
            report["rows"].append(row)
            print(i + 1, "/", len(jobs), name, method, row["error"] or "ok", row.get("detail", ""), flush=True)
            checkpoint()
        if args.live:
            report["summary"] = summary(report["rows"], block, methods)
            for n in names:
                hashes = {r["pre_hash"] for r in report["rows"] if r["id"] == n and "pre_hash" in r}
                if len(hashes) > 1 or (block in ("calendar", "replicate") and hashes and hashes != {
                        r["pre_hash"] for r in ref["calendar"] if r["id"] == n}):
                    raise RuntimeError("Mismatched starting states: " + n)
        report["frozen_unchanged"] = freeze() == frozen
        report["complete"] = (report["frozen_unchanged"] and len(report["rows"]) == len(jobs)
                              and (args.live or (report.get("offline_complete") is True
                                                 and report.get("v2_complete") is True))
                              and all(not r["error"] and not r.get("trace_gap") for r in report["rows"]))
    except Exception as exc:
        report["exception"] = type(exc).__name__
        report["where"] = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-5:]]
        if not args.live:
            report["detail"] = traceback.format_exc()[-1800:]
            print(report["detail"], flush=True)
    finally:
        checkpoint()
    return int(not report["complete"])


if __name__ == "__main__":
    sys.exit(main())
