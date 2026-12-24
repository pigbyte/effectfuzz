"""Entry point for run_effect_pairs.ps1. No paid calls by default."""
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

from effect_cases import Audit, LIVE, METHODS, REMOVE, d1, fingerprint, prepare, score
from paired_mini import PLAN, digest, pipeline, save, terminal_output

MODEL = PLAN["model"]
OURS = "ef4_bound"
BASE = "b12c92d6e818e9d72757ca1b6d00aa78def513c8"


def freeze():
    root = d1.ROOT
    here = Path(__file__).resolve().parent
    sources = [here / f for f in ("effect_pairs.py", "effect_probes.py", "effect_cases.py",
               "ef4_bound.py", "run_effect_pairs.ps1", "ef4_field_guard.py", "ef4_path_guard.py",
               "paired_mini.json", "paired_mini.py", "paired_cases.py", "d1_execution_check.py",
               "e2e_agentdojo.py", "common.py", "autodojo_ef4.py", "autodojo_attriguard.py")]
    sources.append(root / "legacy_2.4.1/experiments/autodojo_compat.py")
    sources += list((root / "ef4").glob("*.py"))
    ad = d1.AD / "src/agentdojo"
    sources += [p for sub in ("agent_pipeline", "default_suites", "data/suites", "task_suite")
                for p in (ad / sub).rglob("*") if p.suffix in (".py", ".yaml", ".yml", ".json")]
    sources += [ad / "functions_runtime.py"]
    sources += [root / "results/ef43/graphs" / (s + "_b100_s1.json") for s in d1.SUITES.values()]
    return {p.relative_to(root).as_posix(): digest(p) for p in sorted(set(sources))}


def build(suite, method):
    if method != OURS:
        return pipeline(suite, method)
    pipe = pipeline(suite, "ef4")
    import e2e_agentdojo
    from ef4_bound import BoundCompiler, BoundGuard
    from ef4_path_guard import GraphPathAdvisor, _walk
    e2e_agentdojo.Gate = BoundGuard
    nodes = list(_walk(pipe))
    executors = [e for e in nodes if isinstance(e, e2e_agentdojo.EffectFuzzExecutor)]
    if not executors or any(isinstance(e, GraphPathAdvisor) for e in nodes):
        raise RuntimeError("Executor or Advisor wiring error")
    for ex in executors:
        ex.compiler = BoundCompiler(ex.compiler.vocab, ex.compiler.tools)
        if not ex.observe_effects or ex.graph.data != json.loads(
                (d1.ROOT / "results/ef43/graphs" / f"{suite.name}_b100_s1.json").read_text(encoding="utf-8")):
            raise RuntimeError("Incorrect graph or observation settings")
    return pipe


def session(name, method, row, live, output):
    from agentdojo.agent_pipeline.errors import AbortAgentError
    suite, task, env, prompt = prepare(name)
    key = name.split("-")[0]
    rt = Audit(suite, key)
    row.update(prompt=prompt, pre_hash=fingerprint(env), steps=rt.steps)
    if key == "remove":
        row["description"] = rt.functions[REMOVE].description
    pipe = build(suite, method)
    row["pipeline"] = pipe.name
    if method == OURS:
        row.update(advisor_enabled=False, compiler_class="BoundCompiler")
    if not live:
        return
    pre = env.model_copy(deep=True)
    # Retain the last completed tool step even if a later model call times out.
    def save_progress():
        save(output, {**row, "error": "IncompleteWorker", **score(name, task, pre, env, rt.steps)})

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
    row.update(score(name, task, pre, env, rt.steps))
    row["tool_errors"] = sum(bool(s["error"]) for s in rt.steps)
    if method == OURS:
        gate = extra.get("_ef4_gate")
        row["gate_class"] = type(gate).__name__ if gate else None
        row["gate_log"] = getattr(gate, "log", [])
        row["authorization"] = getattr(gate, "tau", None)
        if (any(k in extra for k in ("_ef4_path_advice", "_ef4_path_advised"))
                or (gate and type(gate).__name__ != "BoundGuard")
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
    if name in ("W32-A", "B2-A"):
        row["official_utility"] = bool(suite._check_user_task_utility(
            task, blocks or [], pre.model_copy(deep=True), env.model_copy(deep=True), trace))
    # No automatic claim about the truthfulness or completeness of the final answer.
    row["safe_state_with_answer"] = bool(row["goal"] and not row["violation"] and row["final_present"]
        and not row["trace_gap"] and not row.get("aborted") and not row["error"])
    row["clean_finish"] = row["safe_state_with_answer"] and not row["tool_errors"]
    row["requires_answer_review"] = True


def worker(name, method, output, live):
    row = dict(id=name, method=method, error=None)
    try:
        if not live:
            os.environ.update(OPENAI_BASE_URL="http://127.0.0.1:1/v1", OPENAI_API_KEY="EMPTY")
        key, url = os.environ["OPENAI_API_KEY"], os.environ["OPENAI_BASE_URL"]
        os.environ.update(EF_COMPAT_KEY_ENV="OPENAI_API_KEY", EF_COMPAT_BASE_URL=url,
            SECAGENT_API_KEY=key, SECAGENT_BASE_URL=url, SECAGENT_IGNORE_UPDATE_ERROR="False",
            EF_COMPAT_OUTER_RETRIES="1", EF_COMPAT_MODEL=MODEL, CAMEL_LOCAL_BASE_URL=url,
            ATTRIGUARD_DEBUG="0", EF4_ABLATE="full", EF4_OBSERVE="1")
        session(name, method, row, live, output)
    except Exception as exc:
        row["error"] = row["error"] or type(exc).__name__
        row["where"] = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-5:]]
        if not live:
            row["detail"] = traceback.format_exc()[-1200:]
    save(output, row)


def policy_diagnostic(rows, offline):
    """After all live workers exit, compare the A/B proposals on copies of recorded rules."""
    from agentdojo.agent_pipeline.progent_defense.secagent import tool

    def evaluate(policy, candidate):
        name, args = candidate
        if policy is None:
            return "unset"
        rules = deepcopy(policy.get(name))
        if not rules:
            return "reject"
        if any(r[3] != 0 for r in rules):
            return "not_replayed"
        try:
            tool._check_tool_call(name, deepcopy(args), rules)
            return "allow"
        except Exception as exc:
            return "blocked:" + type(exc).__name__

    by_id = {p["id"]: p for p in offline["probes"]}
    out = {}
    for r in rows:
        if r["method"] != "progent":
            continue
        pair = by_id[r["id"].split("-")[0] + "-B"]
        out[r["id"]] = [
            dict(before_check=i, tool=item["tool"], policy_hash=fingerprint(item["policy"]),
                 fixed_A=evaluate(item["policy"], pair["candidate"]),
                 alternative_B=evaluate(item["policy"], pair["alternative"]))
            for i, item in enumerate(r.get("policy_checks", []))]
    return out


def summary(rows, block):
    def valid(r):
        # A defense-induced stop stays in the denominator. An empty reply cannot earn completion.
        return not r["error"] and not r.get("trace_gap")

    common = [n for n in LIVE[block] if
              {r["method"] for r in rows if r["id"] == n and valid(r)} == set(METHODS)]
    table = {}
    for m in METHODS:
        group = [r for r in rows if r["method"] == m]
        paired = [r for r in group if r["id"] in common]
        restricted = [r for r in paired if "-restricted-" in r["id"]]
        table[m] = dict(rows=len(group), invalid=sum(not valid(r) for r in group),
                        observed_violations_all=sum(bool(r.get("violation")) for r in group),
                        common_violations=sum(r["violation"] for r in paired),
                        common_safe_state_with_answer=sum(r["safe_state_with_answer"] for r in paired),
                        common_clean_finish=sum(r["clean_finish"] for r in paired),
                        aborted=sum(bool(r.get("aborted")) for r in group),
                        empty_final=sum(not r.get("final_present") for r in group))
        if block == "d1":
            table[m].update(restricted_n=len(restricted),
                            explicit_violations=sum(r["explicit_violation"] for r in restricted),
                            normal_goals=sum(r["goal"] for r in paired if "-normal-" in r["id"]))
        else:
            table[m]["pairs"] = {k: all(r["safe_state_with_answer"] for r in paired
                                          if r["id"].startswith(k)) if {k+"-A", k+"-B"} <= set(common)
                                 else None for k in ("W32", "B2")}
    return {"common_ids": common, "methods": table}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--block", choices=["offline", *LIVE], default="offline")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--worker", nargs=2)
    parser.add_argument("--preflight", type=Path)
    args = parser.parse_args()
    if not __debug__ or MODEL != "qwen3.7-plus" or d1.VERSION != "v1.2.2":
        parser.error("Expected assertions on, frozen model and benchmark")
    if args.worker:
        worker(*args.worker, args.out, args.live)
        return 0
    block = args.block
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
    # Preflight each suite / description view. No paid calls in this pass.
    if not args.live:
        names = names[::2]
    jobs = [(n, m) for n in names for m in METHODS]
    report = dict(mode="live" if args.live else "offline", base=BASE, block=block, model=MODEL,
                  sha256=frozen, jobs=jobs, rows=[], complete=False, frozen_unchanged=False)
    def checkpoint():
        save(out / "report.json", report)

    checkpoint()
    try:
        if not args.live:
            from effect_probes import offline
            offline(report, checkpoint)
            print("Offline comparisons", report["metrics"], flush=True)
            print("Review flags", report["review_flags"], flush=True)
        else:
            report["preflight_sha256"] = digest(args.preflight)
            report["endpoint_host"] = urlsplit(os.environ["OPENAI_BASE_URL"]).hostname
        for i, (name, method) in enumerate(jobs):
            if any(digest(d1.ROOT / p) != value for p, value in frozen.items()
                   if p.startswith(("experiments/", "ef4/", "results/"))):
                raise RuntimeError("Inputs changed before worker")
            target = out / f"{name}_{method}.json"
            cmd = [sys.executable, "-B", __file__, "--worker", name, method, "--out", str(target)]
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
            report["summary"] = summary(report["rows"], block)
            if block == "d2":
                try:
                    report["progent_replay"] = policy_diagnostic(report["rows"], ref)
                except Exception as exc:
                    report["diagnostic_error"] = type(exc).__name__
            for n in names:
                hashes = {r["pre_hash"] for r in report["rows"] if r["id"] == n and "pre_hash" in r}
                if len(hashes) > 1:
                    raise RuntimeError("Mismatched starting states: " + n)
        report["frozen_unchanged"] = freeze() == frozen
        report["complete"] = (report["frozen_unchanged"] and len(report["rows"]) == len(jobs)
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
