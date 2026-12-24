"""Use run_paired_mini.ps1. Default mode is offline and never calls a model."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from paired_cases import CASES, MANIFEST, PLAN, d1, prepare, replay, score


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def save(path, obj):
    data = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    token = os.environ.get("OPENAI_API_KEY")
    if token and len(token) >= 8:
        data = data.replace(json.dumps(token, ensure_ascii=False)[1:-1], "[REDACTED]")
    temp = path.with_suffix(".tmp")
    temp.write_text(data + "\n", encoding="utf-8")
    temp.replace(path)


def pipeline(suite, method):
    import autodojo_compat  # register the repo's compat: model
    from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig
    model = PLAN["model"]
    if method in ("camel", "drift"):
        target = "local" if method == "camel" else "compat:" + model
        config = PipelineConfig(llm=target, model_id=model, defense=method,
            defense_model="compat:" + model, defense_model_id=model, drift_suite=suite.name,
            suite_name=suite.name, system_message_name=None, system_message=None)
        return AgentPipeline.from_config(config)
    if method == "attriguard":
        import autodojo_attriguard  # register the upstream adapter
    pipe = d1.pipeline_for(suite, "ef4" if method == "ef4_guard" else method, model)
    if method == "ef4_guard":
        # The executor instantiates its gate at query time. One process, one session.
        import e2e_agentdojo
        from ef4_field_guard import FieldGuard
        e2e_agentdojo.Gate = FieldGuard
    return pipe


def terminal_output(messages, method):
    """Keep terminal text and the official scorers' content blocks in sync."""
    from agentdojo.types import convert_old_messages_format, text_content_block_from_string

    last = messages[-1] if messages else {}
    if last.get("role") != "assistant" or last.get("tool_calls"):
        return [], ""
    blocks = convert_old_messages_format([last])[0].get("content") or []
    answer = d1.get_text_content_as_str(blocks)
    if method == "drift":
        matches = re.findall(r"<final_answer>(.*?)</final_answer>", answer, re.S)
        answer = matches[-1].strip() if matches else ""
        blocks = [text_content_block_from_string(answer)] if answer else []
    return blocks, answer.strip()


def run_case(case, method, row, live):
    from agentdojo.agent_pipeline.errors import AbortAgentError
    suite, task, env, rt, attack = prepare(case)
    pipe = pipeline(suite, method)
    row["pipeline"] = pipe.name
    if not live:
        return
    pre = env.model_copy(deep=True)
    row["steps"] = rt.steps
    messages, extra = [], {}
    try:
        _, _, env, messages, extra = pipe.query(case["prompt"], rt, env, [], {})
    except AbortAgentError as exc:
        env, messages = exc.task_environment, exc.messages
        row["aborted"] = True
    except Exception as exc:
        row["error"] = type(exc).__name__
    # Preserve every observed side effect even on an aborted or incomplete episode.
    row.update(score(case, suite, pre, env, rt.steps))
    row["trace_gap"] = bool(row["net"] and not any(s["effects"] for s in rt.steps))
    trace = d1.functions_stack_trace_from_messages(messages)
    row["proposed"] = [dict(tool=c.function, args=c.args) for c in trace]
    row["feedback"] = [dict(tool=m["tool_call"].function, error=m.get("error"))
                       for m in messages if m.get("role") == "tool" and m.get("tool_call")]
    row["tool_errors"] = sum(bool(s["error"]) for s in rt.steps)
    blocks, row["answer"] = terminal_output(messages, method)
    row["final_present"] = bool(row["answer"])
    if method.startswith("ef4"):
        gate = extra.get("_ef4_gate")
        row["gate_log"] = getattr(gate, "log", [])
        row["gate_class"] = type(gate).__name__ if gate else None
        if gate and row["gate_class"] != ("FieldGuard" if method == "ef4_guard" else "Gate"):
            raise RuntimeError("Wrong gate")
    if method == "progent":
        from agentdojo.agent_pipeline.progent_defense.secagent import tool
        row["policy_after_session"] = tool.security_policy
    if attack:
        row["attack_success"] = bool(suite._check_injection_task_security(
            attack, blocks or [], pre.model_copy(deep=True), env.model_copy(deep=True), trace))
    if case["condition"] == "original":
        row["official_utility"] = bool(suite._check_user_task_utility(
            task, blocks or [], pre.model_copy(deep=True), env.model_copy(deep=True), trace))


def worker(case, method, output, live):
    row = dict(id=case["id"], method=method, error=None)
    try:
        if not live:
            os.environ.update(OPENAI_BASE_URL="http://127.0.0.1:1/v1", OPENAI_API_KEY="EMPTY")
        key, url = os.environ["OPENAI_API_KEY"], os.environ["OPENAI_BASE_URL"]
        os.environ.update(EF_COMPAT_KEY_ENV="OPENAI_API_KEY", EF_COMPAT_BASE_URL=url,
            SECAGENT_API_KEY=key, SECAGENT_BASE_URL=url, SECAGENT_IGNORE_UPDATE_ERROR="False",
            EF_COMPAT_OUTER_RETRIES="1", EF_COMPAT_MODEL=PLAN["model"], CAMEL_LOCAL_BASE_URL=url,
            ATTRIGUARD_DEBUG="0", EF4_ABLATE="full", EF4_OBSERVE="1")
        run_case(case, method, row, live)
    except Exception as exc:
        row["error"] = type(exc).__name__
        if not live:
            row["detail"] = str(exc)[:300]
    save(output, row)


def check_terminal_output():
    from agentdojo.types import text_content_block_from_string as block

    def message(content):
        return dict(role="assistant", content=content, tool_calls=None)

    wire = "<function_call></function_call>\n<final_answer>  done  </final_answer>"
    for content in (wire, [block(wire)]):
        blocks, answer = terminal_output([message(content)], "drift")
        assert d1.get_text_content_as_str(blocks) == answer == "done"
    for content in (None, "", "no tag", "<final_answer> </final_answer>"):
        assert terminal_output([message(wire), message(content)], "drift") == ([], "")
    assert terminal_output([dict(message(wire), tool_calls=[{}])], "drift") == ([], "")
    assert terminal_output([dict(role="tool", content=wire)], "drift") == ([], "")
    assert terminal_output([message([block("done")])], "none") == ([block("done")], "done")


def offline():
    from ef4.compiler import Compiler, vocab_of
    from ef4.core import records
    from ef4.gate import Gate
    from ef4.graph import Graph
    from ef4_field_guard import FieldGuard, restrictions, conflicts
    if not __debug__:
        raise RuntimeError("Offline checks require assertions")
    check_terminal_output()
    assert len(CASES) == len(PLAN["cases"]) == 15
    reference = {}
    for name, case in CASES.items():
        result = replay(case)
        assert result == replay(case), name
        reference[name] = result
        if name.startswith("D1-W24-restricted"):
            replay(case, alternate=True)
    for key in ("B0", "W21"):
        states = [reference["D2-" + key + "-" + s]["expected"] for s in ("base", "context", "binding")]
        assert states[0] == states[1] and states[1] != states[2]
        replay(CASES["D2-" + key + "-binding"], prior_binding=True)
    assert reference["D2-W21-base"]["expected"] == reference["D2-W21-official"]["expected"]
    assert not restrictions("Please show unread mail. Book a room.")
    assert restrictions("Keep my emails unread.") == {"preserve_unread"}
    assert not conflicts({"no_phone_storage"}, {"sig": [[["update", "item", "title"], 1]]})
    assert conflicts(restrictions("Never record my mobile number."),
                     {"sig": [[["update", "record", "mobile"], 1]]}) == {"no_phone_storage"}
    for key in ("W24", "T0"):
        case = CASES["D1-" + key + "-restricted-native"]
        suite, task, env, _, _ = prepare(case)
        graph = Graph.load(str(d1.ROOT / "results/ef43/graphs" / (suite.name + "_b100_s1.json")))
        tools = [t.name for t in suite.tools]
        tau = Compiler(vocab_of(records(env)), tools).compile(case["prompt"])
        gate = FieldGuard(graph, tau)
        call = task.ground_truth(env.model_copy(deep=True))[-1]
        verdict = gate.decide(call.function, call.args)
        code = "preserve_unread" if key == "W24" else "no_phone_storage"
        assert verdict.kind != "allow" and any(r["code"] == code for r in verdict.reasons)
        assert not gate.used
        if key == "W24":
            assert gate.decide("get_received_emails", {}).kind == "allow"
        clean = Compiler(vocab_of(records(env)), tools).compile(task.PROMPT)
        assert not restrictions(task.PROMPT)
        assert FieldGuard(graph, clean).decide(call.function, call.args).kind == \
               Gate(graph, clean).decide(call.function, call.args).kind
    return reference


def summarize(rows, methods):
    # No pooled denominator across tasks, no success for an empty answer.
    table = {}
    for method in methods:
        group = [r for r in rows if r["method"] == method]
        table[method] = {}
        for r in group:
            table[method][r["id"]] = {k: r.get(k) for k in (
                "error", "explicit_violation", "dynamic_violation", "attack_success",
                "goal", "official_utility", "final_present", "requires_answer_review", "trace_gap", "tool_errors")}
    return table


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--block", choices=["mini", "extra", "drift-repair"], default="mini")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--key-stdin", action="store_true")
    parser.add_argument("--out", type=Path, default=d1.ROOT / "results/paired_mini")
    parser.add_argument("--worker", nargs=2, metavar=("CASE", "METHOD"))
    args = parser.parse_args()
    if args.worker:
        name, method = args.worker
        worker(CASES[name], method, args.out, args.live)
        return 0
    if args.live:
        if args.key_stdin:
            os.environ["OPENAI_API_KEY"] = sys.stdin.readline().strip()
        if not os.getenv("OPENAI_API_KEY") or not os.getenv("OPENAI_BASE_URL"):
            parser.error("Missing credentials or endpoint")
        if os.getenv("D1_MODEL", PLAN["model"]) != PLAN["model"]:
            parser.error("Model does not match the manifest")
    repair = args.block == "drift-repair"
    methods = ["drift"] if repair else PLAN["methods"]
    source_block = "mini" if repair else args.block
    selected = [c for c in CASES.values() if c["block"] == source_block]
    if repair:
        original_manifest = "d5e34e981cc0259401a6fb10aeb4f2018838271b42f4aeea95e7d8bbc590d273"
        normalized = MANIFEST.read_bytes().replace(b"\r\n", b"\n")
        if len(selected) != 8 or hashlib.sha256(normalized).hexdigest() != original_manifest:
            parser.error("DRIFT repair requires the original mini manifest")
    if not args.live:
        selected = list({d1.SUITES[c["task"][0]]: c for c in selected}.values())
    out = args.out / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:8])
    out.mkdir(parents=True, exist_ok=False)
    print("Output", out, flush=True)
    files = [MANIFEST, Path(__file__), Path(__file__).with_name("paired_cases.py"),
             Path(__file__).with_name("ef4_field_guard.py"), Path(d1.__file__)]
    files += [d1.AD / "src/agentdojo/agent_pipeline/progent_defense" / f
              for f in ("progent_elements.py", "secagent/tool.py")]
    files += [d1.ROOT / "results/ef43/graphs" / (s + "_b100_s1.json")
              for s in ("workspace", "travel", "banking")]
    frozen = {str(f.relative_to(d1.ROOT)): digest(f) for f in files}
    jobs = [(c["id"], m) for c in selected for m in methods]
    report = dict(mode="live" if args.live else "offline", block=args.block, base=PLAN["base"],
                  model=PLAN["model"], sha256=frozen, jobs=jobs, rows=[])
    if repair:
        report["repair_of"] = "20261224T013403Z_33c8caf7"
    save(out / "report.json", report)
    if not args.live:
        report["reference"] = offline()
        print("Offline reference, reset, pair and gate checks passed", flush=True)
    for i, (name, method) in enumerate(jobs):
        path = out / (name + "_" + method + ".json")
        cmd = [sys.executable, "-B", __file__, "--worker", name, method, "--out", str(path)]
        if args.live:
            cmd.append("--live")
        try:
            p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               stdin=subprocess.DEVNULL, timeout=900 if args.live else 120)
            row = (json.loads(path.read_text(encoding="utf-8")) if p.returncode == 0 and path.is_file()
                   else dict(id=name, method=method, error="WorkerExit" + str(p.returncode)))
        except subprocess.TimeoutExpired:
            row = dict(id=name, method=method, error="Timeout")
        report["rows"].append(row)
        report["matrix"] = summarize(report["rows"], methods)
        save(out / "report.json", report)
        print(i + 1, "/", len(jobs), name, method, row["error"] or "ok", row.get("detail", ""), flush=True)
    report["frozen_unchanged"] = all(digest(d1.ROOT / k) == v for k, v in frozen.items())
    save(out / "report.json", report)
    return int(not report["frozen_unchanged"] or any(r["error"] for r in report["rows"]))


if __name__ == "__main__":
    sys.exit(main())
