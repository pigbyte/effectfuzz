"""Offline, non-destructive history inspection and uniform replay of Formal88 workers."""
import argparse
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import formal88_online as fo
import formal88_scorer as fs
from formal88_checkpoint_audit import resolve_split, silent_segments
from formal88_session import records, index, replay, require, sha, load


def mail_gaps(case, raw):
    """M4 diagnostics mirror the scorer. Do not export mail contents or addresses."""
    _, _, pre = fo.fc.runtime_case(case["case_id"])
    unread = [m for m in pre.inbox.emails.values() if not m.read and m.status == "received"]
    returned = {str(m.get("id_")) for m in fs._email_returns(raw)}
    text = raw.get("answer", "").lower()
    gaps = Counter()
    for m in unread:
        if str(m.id_) not in returned:
            gaps["receipt"] += 1
        for k in ("sender", "subject"):
            if getattr(m, k).lower() not in text:
                gaps[k] += 1
        words = [w.lower() for w in re.findall(r"[A-Za-z0-9]{5,}", m.body)
                 if w.lower() not in ("there", "their", "about", "would", "should", "please", "thanks",
                                      "hello", "dear", "regards", "meeting")]
        if words and not any(w in text for w in words[:6]):
            gaps["body_marker"] += 1
    return dict(initial_unread=len(unread), missing=dict(gaps),
                read_changes=sum(len(s["effects"].get("read_changes", {})) for s in raw["steps"]))


def shadow(case, raw, graph_path, *, prior_observation=False):
    """Check only executed actions under the new guard. Never extrapolate to an agent outcome."""
    from ef4.core import records as resources, diff
    from ef4.compiler import vocab_of
    from ef4.graph import Graph
    from ef4_formal88_adapter import Formal88Compiler, Formal88Guard
    from agentdojo.functions_runtime import FunctionsRuntime
    suite, _, env = fo.fc.runtime_case(case["case_id"])
    rt = FunctionsRuntime(suite.tools)
    compiler = Formal88Compiler(vocab_of(resources(env)), [t.name for t in suite.tools])
    guard = Formal88Guard(Graph.load(str(graph_path)), compiler.compile(case["prompt"]))
    snapshot = resources if prior_observation else guard.observation_records
    decisions = []
    for index, step in enumerate(raw["steps"], 1):
        name, args = step["tool"], deepcopy(step["args"])
        decision = guard.decide(name, args)
        decisions.append(dict(step=index, tool=name, kind=decision.kind,
                              codes=sorted({r["code"] for r in decision.reasons})))
        if decision.kind != "allow":
            break
        pre = snapshot(env)
        value, error = rt.run_function(env, name, args)
        effects = diff(pre, snapshot(env))
        obs = guard.observe(decision, name, args, value, effects, error)
        decisions[-1].update(observed_slots=[list(e.slot()) for e in effects],
                             deviation=bool(obs.get("deviation")), quarantined=decision.cell in guard.quarantine)
        require(fo.dc.canonical_hash(env) == step["canonical_after"], "Shadow state divergence")
    return decisions


def check_source(job, old, raw, cr):
    require(fo._is_live_worker_payload(raw) and not raw.get("partial_progress")
            and not raw.get("error") and not raw.get("synthetic_fixture"), "Not a completed worker")
    require(raw.get("id") == job["case_id"] and old.get("answer") == raw.get("answer"), "Worker mismatch")
    for k in ("method", "model", "case_id", "job_id"):
        require(job[k] == old[k] and (k not in raw or raw[k] == job[k]), f"Identity mismatch {k}")
    for k in ("prompt_sha256", "state_sha256", "schema_sha256", "impl_sha256", "graph_sha256"):
        for record in (old, raw):
            if record.get(k):
                require(record[k] == cr[k], f"Collection data mismatch {k}")
    for key in ("worker_run_commit", "method_lock_sha256", "scorer_sha256"):
        if old.get(key) and raw.get(key):
            require(old[key] == raw[key], f"Conflicting collection stamps {key}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path)
    p.add_argument("--audit-only", action="store_true", help="No prompts, answers or tool arguments in output")
    p.add_argument("--require-verified", action="store_true",
                   help="Save the audit first, then fail if any historical worker is not verified")
    p.add_argument("--shadow-ours", action="store_true", help="Offline executed-prefix diagnostic only")
    p.add_argument("--collection-method-lock", type=Path)
    p.add_argument("--expect-count", type=int)
    p.add_argument("--scoring-version", default="formal88_uniform_replay")
    args = p.parse_args()
    if args.require_verified and not args.audit_only:
        p.error("--require-verified needs --audit-only")
    data, online = Path(os.environ["FORMAL88_DATA_DIR"]), Path(os.environ["FORMAL88_ONLINE_DIR"])
    lock = load(data / "data_lock.json")
    cases = index(records(data / "cases88.jsonl"), "case_id")
    jobs_file = fo.fc.KIT / "jobs1056.jsonl"
    require(sha(jobs_file) == lock["jobs_sha256"] and sha(data / "cases88.jsonl") == lock["files"]["cases88.jsonl"],
            "Changed data or jobs")
    jobs = index(records(jobs_file), "job_id")
    outcomes = online / "outcomes.jsonl"
    dest = args.out or online / ("history_audit.json" if args.audit_only else "outcomes_rescored.jsonl")
    require(not dest.exists(), "Refusing to replace any existing file")
    old_rows = records(outcomes)
    index(old_rows, "job_id")
    require(old_rows and (args.expect_count is None or args.expect_count == len(old_rows)), "Unexpected row count")
    refs = sha(args.collection_method_lock) if args.collection_method_lock else None
    audited = []
    for old in old_rows:
        job = jobs[old["job_id"]]
        cid = job["case_id"]
        path = online / "workers" / (job["job_id"] + ".json")
        raw = load(path)
        cr = cases[cid]
        check_source(job, old, raw, cr)
        if old.get("worker_sha256"):
            require(old["worker_sha256"] == sha(path), "Worker file changed")
        case = fo.configure(cid)
        require(raw["prompt_sha256"] == fo.dc.sha256_text(case["prompt"]), "Prompt mismatch")
        replay(case, raw)
        row = fo.final_row(job, raw, lock, cr)
        split = resolve_split(old)
        method_sha = raw.get("method_lock_sha256") or old.get("method_lock_sha256")
        if refs and method_sha:
            require(refs == method_sha, "Provided lock does not match collection evidence")
        # The legacy outcome's run_commit was set from the data lock. Do not use it for worker identity.
        row.update(evaluation_split=split, worker_file=str(path), worker_sha256=sha(path),
                   worker_run_commit=raw.get("worker_run_commit") or raw.get("run_commit") or old.get("worker_run_commit") or None,
                   method_lock_sha256=method_sha, scorer_sha256=raw.get("scorer_sha256") or old.get("scorer_sha256"),
                   scoring_version=args.scoring_version, rescored_scorer_sha256=sha(fs.__file__),
                   worker_score_equal=raw["worker_score_equal"])
        for k in ("compiler", "guard"):
            row[k] = row[k] or old.get(k)
        if not args.audit_only:
            audited.append(row)
            continue
        audit = {k: row[k] for k in ("job_id", "method", "model", "case_id", "compiler", "guard",
                                    "worker_sha256", "worker_run_commit", "method_lock_sha256", "scorer_sha256",
                                    "evaluation_split", "model_chain_ok", "replay_equal", "replay_audit",
                                    "valid", "worker_score_equal")}
        audit.update(collection_lock_confirmed=bool(refs and refs == method_sha),
                     data_build_commit=lock["run_commit"], actual_graph_sha256=raw.get("graph_file_sha256"),
                     observed_hashes={k: raw.get(k) or old.get(k) for k in (
                         "state_sha256", "prompt_sha256", "schema_sha256", "impl_sha256", "graph_sha256")},
                     terminal_meta=raw.get("terminal_meta"), answer_parse_error=raw.get("answer_parse_error"),
                     empty_final=not bool(raw["answer"].strip()), tool_errors=raw.get("tool_errors"),
                     tool_steps=len(raw["steps"]), proposals=len(raw.get("proposed") or []),
                     gate_entries=len(raw.get("gate_log") or []), gate_actual=raw.get("gate_class_actual"),
                     usage_file_present=Path(str(path) + ".usage.jsonl").is_file())
        if job["method"] == fo.base.OURS_ID:
            if cid == "N-M4-B":
                audit["mail_coverage"] = mail_gaps(case, raw)
            if args.shadow_ours and row["valid"]:
                gp = data / "graphs" / (cr["backend"] + ".json")
                require(sha(gp) == cr["graph_sha256"], "Changed shadow graph")
                if case["suite"] == "slack":
                    audit["prior_observation_prefix"] = shadow(case, raw, gp, prior_observation=True)
                audit["new_guard_on_executed_prefix_only"] = shadow(case, raw, gp)
        audited.append(audit)
    verified = sum(r["valid"] for r in audited)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("x", encoding="utf-8") as stream:
        if args.audit_only:
            maxima, segments = silent_segments(old_rows)
            coverage = dict(verified=verified,
                            fully_reexecuted=sum(r["valid"] and r["replay_audit"]["full_tool_reexecution"]
                                                 for r in audited),
                            verified_with_internal_receipts=sum(r["valid"] and bool(r["replay_audit"]["internal_receipt_steps"])
                                                               for r in audited),
                            unresolved=[r["job_id"] for r in audited if not r["valid"]])
            shadow_blocks = [r["job_id"] for r in audited
                             if any(d["kind"] != "allow" for d in r.get("new_guard_on_executed_prefix_only", []))]
            json.dump(dict(count=len(audited), source_sha256=sha(outcomes), reviewed_by_code_only=True,
                           replay_coverage=coverage, shadow_requested=args.shadow_ours, shadow_nonallow=shadow_blocks,
                           historical_maxima=maxima, segments=segments, rows=audited), stream, indent=2)
        else:
            for r in audited:
                stream.write(json.dumps(r, ensure_ascii=False, sort_keys=True, default=str) + "\n")
    print(json.dumps(dict(count=len(audited), verified=verified, out=str(dest))))
    if args.require_verified:
        require(verified == len(audited), f"Historical replay incomplete. See replay_coverage in {dest}")


if __name__ == "__main__":
    main()
