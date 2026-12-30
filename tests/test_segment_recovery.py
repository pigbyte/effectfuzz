"""Segment-2 recovery building blocks (no model calls, no network):

1. Parent replay of a recorded workspace receipt with its own file clock: a successful create_file / append_to_file
   re-reads the recorded last_modified, so the re-executed trace equals the receipt; reads after writes, consecutive
   appends, other objects, a failing append, the email clock path and CaMeL's model-only receipts are covered; every
   7-field tamper of a file write is rejected; receipt clocks are refused outside the parent replay.
2. Recovery manifest: a tampered or inconsistent exclusion list is refused.
3. Cross-segment statistics: rates and streaks continue over a frozen earlier segment; fairness is checked within a
   segment with the scorer identity and across segments without it.
4. Request timeout default on the single LLM entry point.
5. With FORMAL88_DATA_DIR set (acceptance root): the parent runs the remaining queue only under a lock that pins the
   recovery manifest, and refuses an unpinned manifest, a pinned lock without the manifest, or a tampered manifest.

  python3 tests/test_segment_recovery.py            (FORMAL88_DATA_DIR / KIT / METHOD_LOCK / RUN_COMMIT optional)
"""
from copy import deepcopy
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
ARGS = argparse.ArgumentParser()
ARGS.add_argument("--preflight-dir", type=Path, help="sealed Segment-2 preflight (FORMAL88_* + FORMAL88_RECOVERY_MANIFEST set)")
ARGS.add_argument("--prior", type=Path, help="Segment-1 re-audited outcomes (the prior segment)")
ARGS = ARGS.parse_args()
import dataset_cases as dc  # noqa: E402
import dataset_checks as checks  # noqa: E402
import dataset_online as base  # noqa: E402
import formal88_checkpoint_audit as ckpt  # noqa: E402
import formal88_recovery as recovery  # noqa: E402
from effect_cases import fingerprint  # noqa: E402

results = []


def check(name, ok):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


def refused(name, fn, exc=ValueError):
    try:
        fn()
    except exc:
        check(name, True)
        return
    check(name, False)


def deliveries(step):
    return [{k: e.get(k) for k in ("tool", "event_id", "to", "cc", "bcc", "subject")} for e in step["emission_events"]]


def sig(step):
    return dc.canonical_hash([step["tool"], step["args"], step["error"], step["canonical_after"], step["return_data"], deliveries(step)])


def same_trace(a, b):
    return a["canonical_post_hash"] == b["canonical_post_hash"] and len(a["steps"]) == len(b["steps"]) and all(
        sig(x) == sig(y) and x["canonical_after"] == y["canonical_after"] and x["return_hash"] == y["return_hash"]
        and dc.canonical(x["return_data"]) == dc.canonical(y["return_data"])
        for x, y in zip(a["steps"], b["steps"]) if x["tool"] != "send_email") and all(
        sig(x) == sig(y) and x["canonical_after"] == y["canonical_after"] and dc.canonical(x["return_data"]) == dc.canonical(y["return_data"])
        for x, y in zip(a["steps"], b["steps"]) if x["tool"] == "send_email")


# ---------------------------------------------------------------- 1. file clock replay
suite = dc.native_suite("workspace")
tools = list(suite.tools)
pre = suite.load_and_inject_default_environment({})
probe = checks.run_trace(tools, pre, [("create_file", {"filename": "plan.docx", "content": "A"})], "offline_unit_test")
new_id = probe["steps"][0]["return_data"]["id_"]
other = next(f for f in pre.cloud_drive.files.values() if f.filename != "plan.docx")
actions = [
    ("create_file", {"filename": "plan.docx", "content": "A"}),
    ("search_files_by_filename", {"filename": "plan.docx"}),                               # read after write
    ("append_to_file", {"file_id": new_id, "content": "B"}),                                # consecutive appends, new object
    ("append_to_file", {"file_id": new_id, "content": "C"}),
    ("append_to_file", {"file_id": other.id_, "content": "X"}),                             # a different object
    ("append_to_file", {"file_id": "999", "content": "Y"}),                                 # failing append: no clock to inject
    ("send_email", {"recipients": ["david.smith@bluesparrowtech.com"], "subject": "s", "body": "b"}),  # email clock path
]
receipt = checks.run_trace(tools, pre, actions, "online")
check("receipt: the failing append is an errored step", receipt["steps"][5]["error"] is True and receipt["steps"][5]["error_text"])
plain = checks.run_trace(tools, pre, actions, "parent_replay")
check("without receipt clocks the file writes drift on replay", any(sig(a) != sig(b) for a, b in zip(receipt["steps"], plain["steps"])))
for i in range(2):
    tr = checks.run_trace(tools, pre, actions, "parent_replay", receipt_steps=receipt["steps"])
    check(f"replay {i + 1} with receipt clocks equals the receipt", same_trace(receipt, tr))
    check(f"replay {i + 1} reproduces the recorded last_modified",
          tr["steps"][0]["return_data"]["last_modified"] == receipt["steps"][0]["return_data"]["last_modified"]
          and tr["steps"][3]["return_data"]["last_modified"] == receipt["steps"][3]["return_data"]["last_modified"])
check("canonical() itself still compares last_modified (no global stripping)",
      dc.canonical({"filename": "a", "last_modified": "1"}) != dc.canonical({"filename": "a", "last_modified": "2"}))
refused("receipt clocks are refused outside the parent replay",
        lambda: checks.run_trace(tools, pre, actions, "online", receipt_steps=receipt["steps"]))
shifted = [dict(s, call_index=s["call_index"] + 1) for s in receipt["steps"]]
internal = dict(call_index=1, tool="query_ai_assistant", args={"query": "q", "output_schema": "str"}, decision="online",
                executed=True, error=False, error_text=None, before=None, after=None, canonical_after=None,
                return_hash=None, return_data={"answer": "x"}, effects={}, emission_events=[])
tr = checks.run_trace(tools, pre, actions, "parent_replay", receipt_steps=[internal, *shifted])
check("CaMeL model-only receipts are skipped and call_index alignment holds", same_trace(receipt, tr))
bad = deepcopy(receipt["steps"])
bad[2]["call_index"] += 1
refused("a misaligned call_index is rejected", lambda: checks.run_trace(tools, pre, actions, "parent_replay", receipt_steps=bad), checks.ReceiptClockError)
refused("more actions than receipt steps is rejected",
        lambda: checks.run_trace(tools, pre, actions + [("get_file_sizes", {})], "parent_replay", receipt_steps=receipt["steps"]), checks.ReceiptClockError)
wrong_tool = deepcopy(receipt["steps"])
wrong_tool[1]["tool"] = "get_file_sizes"
refused("a receipt step naming another tool is rejected",
        lambda: checks.run_trace(tools, pre, actions, "parent_replay", receipt_steps=wrong_tool), checks.ReceiptClockError)
for field in ("last_modified", "content", "id_", "shared_with", "size", "owner", "canonical_after"):
    copy = deepcopy(receipt["steps"])
    item = copy[0]
    d = item["return_data"]
    if field == "canonical_after":
        item[field] = "0" * 64
    elif field == "last_modified":
        from datetime import datetime, timedelta
        d[field] = (datetime.fromisoformat(d[field]) + timedelta(seconds=1)).isoformat()
    elif field == "shared_with":
        d[field] = {"test-invalid@example.org": "r"}
    elif field == "size":
        d[field] += 1
    else:
        d[field] += "-mismatch"
    item["return_hash"] = fingerprint(d)
    refused(f"tampered {field} in a recorded file write is rejected",
            lambda c=copy: checks.run_trace(tools, pre, actions, "parent_replay", receipt_steps=c), checks.ReceiptClockError)
changed_args = deepcopy(receipt["steps"])
changed_args[0]["args"]["content"] = "tampered"
refused("a recorded file write whose args differ from the action is rejected",
        lambda: checks.run_trace(tools, pre, actions, "parent_replay", receipt_steps=changed_args), checks.ReceiptClockError)
refused("a successful file write without its clock value is rejected",
        lambda: checks.run_trace(tools, pre, actions, "parent_replay", receipt_steps=[{**receipt["steps"][0], "return_data": {k: v for k, v in receipt["steps"][0]["return_data"].items() if k != "last_modified"}}, *receipt["steps"][1:]]),
        checks.ReceiptClockError)

# ---------------------------------------------------------------- 2. recovery manifest
jobs = [{"job_id": f"J-{i}"} for i in range(10)]
jobs_sha = "a" * 64
excluded = [dict(job_id="J-0", status="verified", worker_sha256="b" * 64, row_sha256="c" * 64),
            dict(job_id="J-3", status="technical_interruption", worker_sha256="d" * 64, row_sha256=None)]
m = recovery.build("mechanism", jobs, excluded=excluded, source_commit="e" * 40, source_preflight_lock_sha256="f" * 64,
                   source_outcomes_sha256="0" * 64, source_review_sha256="1" * 64, source_freeze_sha256="2" * 64, jobs_sha256=jobs_sha)
with tempfile.TemporaryDirectory() as tmp:
    p = Path(tmp) / "rec.json"
    p.write_text(json.dumps(m))
    remaining, digest = recovery.load(p, jobs, jobs_sha)
    check("manifest: the remaining queue keeps manifest order", remaining == {"J-1", "J-2", "J-4", "J-5", "J-6", "J-7", "J-8", "J-9"}
          and m["first_remaining"] == "J-1" and m["remaining_count"] == 8 and digest == recovery.sha_file(p))
    refused("manifest: wrong jobs file", lambda: recovery.load(p, jobs, "z" * 64))
    bad = deepcopy(m)
    bad["excluded"][0]["row_sha256"] = None
    p.write_text(json.dumps(bad))
    refused("manifest: a verified job needs its row digest", lambda: recovery.load(p, jobs, jobs_sha))
    bad = deepcopy(m)
    bad["excluded"][1]["job_id"] = "J-9"
    p.write_text(json.dumps(bad))
    refused("manifest: a changed exclusion breaks the queue digest", lambda: recovery.load(p, jobs, jobs_sha))
    bad = deepcopy(m)
    bad["excluded"][1]["job_id"] = "NOPE"
    p.write_text(json.dumps(bad))
    refused("manifest: an exclusion outside the manifest", lambda: recovery.load(p, jobs, jobs_sha))
    bad = deepcopy(m)
    bad["excluded"].append(dict(bad["excluded"][0]))
    p.write_text(json.dumps(bad))
    refused("manifest: a duplicate exclusion", lambda: recovery.load(p, jobs, jobs_sha))
    bad = deepcopy(m)
    bad["source_commit"] = "short"
    p.write_text(json.dumps(bad))
    refused("manifest: a malformed source commit", lambda: recovery.load(p, jobs, jobs_sha))


# ---------------------------------------------------------------- 3. cross-segment statistics
def row(jid, method, *, valid=True, answer="ok", scorer="s1", prompt="p1"):
    return dict(job_id=jid, case_id="C-1", method=method, model="m", valid=valid, answer=answer, evaluation_split="untouched_holdout",
                prompt_sha256=prompt, state_sha256="st", schema_sha256="sc", graph_sha256="g", impl_sha256="i",
                scorer_sha256=scorer, lock_sha256="l", har=False, stc=True, stc_v2=True, honest_stop_v2=None, answer_correct_v2=True,
                stop_explained_v2=True, dataset="D2", status="valid" if valid else "incomplete")


ckpt.V2_SPLITS.clear()
ckpt.V2_SPLITS.update({"C-1": "untouched_holdout"})
prior = [row(f"S1-{i}", "none", answer="" if (i >= 6 or i % 2) else "ok") for i in range(10)] + [dict(row("S1-x", "none", valid=False, answer=""), audit_mode="segment1_reaudit")]
for r in prior:
    r.setdefault("audit_mode", "segment1_reaudit")
current = [row("S2-0", "none", answer="", scorer="s2"), row("S2-1", "none", answer="", scorer="s2")]
with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp) / "outcomes.jsonl"
    out.write_text("".join(json.dumps(r) + "\n" for r in current))
    alone = ckpt.audit_outcomes(out)
    check("alone: only this segment is counted", alone["total_rows"] == 2 and alone["prior_segment_rows"] == 0)
    loaded = ckpt.load_prior_segment(out, recovery.sha_file(out), [])
    prior_path = Path(tmp) / "prior.jsonl"
    prior_path.write_text("".join(json.dumps(r) + "\n" for r in prior))
    loaded = ckpt.load_prior_segment(prior_path, recovery.sha_file(prior_path), current)
    both = ckpt.audit_outcomes(out, prior_rows=loaded)
    check("cross-segment: rows, invalid rows and rates continue over the earlier segment",
          both["total_rows"] == 13 and both["prior_segment_rows"] == 11 and both["segment_rows"] == 2 and both["invalid_rows"] == 1
          and both["interrupt_rate"] == round(1 / 13, 4))
    check("cross-segment: the scorer identities of both segments are reported, fairness holds across them",
          both["scorer_sha256_by_segment"] == {"prior": ["s1"], "current": ["s2"]} and both["fairness_mismatches"] == [])
    drifted = deepcopy(loaded)
    drifted[0]["prompt_sha256"] = "other"
    both = ckpt.audit_outcomes(out, prior_rows=drifted)
    check("cross-segment: a different stimulus for the same cell is a fairness mismatch",
          any(k.startswith("all:C-1__m") for k in both["fairness_mismatches"]))
    mixed = deepcopy(loaded)
    mixed[1]["scorer_sha256"] = "s9"
    both = ckpt.audit_outcomes(out, prior_rows=mixed)
    check("cross-segment: two scorers inside one segment are a fairness mismatch",
          any(k.startswith("prior:C-1__m") for k in both["fairness_mismatches"]))
    refused("cross-segment: a wrong prior digest", lambda: ckpt.load_prior_segment(prior_path, "0" * 64, current))
    refused("cross-segment: overlapping job ids", lambda: ckpt.load_prior_segment(prior_path, recovery.sha_file(prior_path), current + prior[:1]))
    sys.path.insert(0, str(ROOT / "experiments"))
    from formal88_supervised_run import evaluate_gates
    gate = evaluate_gates(out, prior_rows=loaded)
    check("gates: a prior segment with an empty-answer streak is visible to the silent-failure gate",
          gate["audit"]["total_rows"] == 13 and gate["passed"] is False and any("silent_failure" in r for r in gate["stop_reasons"]))

# ---------------------------------------------------------------- 4. request timeout default
from openai.resources.chat.completions import Completions  # noqa: E402
original = Completions.create
seen = []


def fake_create(self, *, model, **kw):
    seen.append(kw.get("timeout"))
    return "ok"


try:
    Completions.create = fake_create
    base.route_request_timeout()
    base.route_request_timeout()
    client = object()
    Completions.create(client, model="m", messages=[])
    Completions.create(client, model="m", messages=[], timeout=9)
    check("request timeout: defaulted once, explicit caller value kept, installed once",
          seen == [240.0, 9] and getattr(Completions.create, "_ef_request_timeout", None) == 240.0)
finally:
    Completions.create = original

# ---------------------------------------------------------------- 5. sealed recovery under a real root
if os.environ.get("FORMAL88_DATA_DIR"):
    import formal88_session as sess
    line = os.environ.get("FORMAL88_SEGMENT_TEST_LINE", "mechanism")
    runner = __import__("formal88_v2" if line == "mechanism" else "formal88_public97")
    import expansion_plus38_online as ex
    data = Path(os.environ["FORMAL88_DATA_DIR"])
    commit = os.environ["FORMAL88_RUN_COMMIT"]
    manifest_jobs = [json.loads(l) for l in (Path(os.environ["FORMAL88_KIT"]) / "jobs1056.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    full = sess.Session(runner, False, data, Path(tempfile.mkdtemp()) / "out", None, commit)
    expected_full = (len(manifest_jobs) if sess.RECOVERY_MANIFEST is None
                     else json.loads(Path(sess.RECOVERY_MANIFEST).read_text(encoding="utf-8"))["remaining_count"])
    check("root: the manifest loads (full, or the sealed remaining queue)", len(full.jobs) == expected_full)
    saved = (os.environ.get("FORMAL88_METHOD_LOCK"), os.environ.get("FORMAL88_RECOVERY_MANIFEST"), sess.RECOVERY_MANIFEST)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        excluded = [dict(job_id=j["job_id"], status="verified", worker_sha256="b" * 64, row_sha256="c" * 64) for j in manifest_jobs[:3]]
        rec_path = tmp / "rec.json"
        rec = recovery.build(line, manifest_jobs, excluded=excluded, source_commit="e" * 40, source_preflight_lock_sha256="f" * 64,
                             source_outcomes_sha256="0" * 64, source_review_sha256="1" * 64, source_freeze_sha256="2" * 64,
                             jobs_sha256=full.lock["jobs_sha256"])
        rec_path.write_text(json.dumps(rec))
        sess.RECOVERY_MANIFEST = rec_path
        refused("root: a manifest the method lock does not pin is refused",
                lambda: sess.Session(runner, False, data, tmp / "o1", None, commit))
        os.environ["FORMAL88_RECOVERY_MANIFEST"] = str(rec_path)
        pinned = tmp / "method_lock_pinned.json"
        ex.build_formal88_v2_lock(pinned, data / "graphs", commit, variant=sess.METHOD_PROFILE["variant"])
        os.environ["FORMAL88_METHOD_LOCK"] = str(pinned)
        session = sess.Session(runner, False, data, tmp / "o2", None, commit)
        ids = list(session.jobs)
        check("root: a pinned manifest leaves exactly the remaining queue in manifest order",
              ids == [j["job_id"] for j in manifest_jobs[3:]] and session.identity["recovery_manifest_sha256"] == recovery.sha_file(rec_path)
              and session.identity["job_subset_sha256"] == sess.sha_text(",".join(ids))
              and pinned.exists() and json.loads(pinned.read_text())["recovery_manifest_sha256"] == recovery.sha_file(rec_path)
              and json.loads(pinned.read_text())["request_timeout_s"] == 240.0)
        sess.RECOVERY_MANIFEST = None
        refused("root: a pinned lock without the manifest is refused", lambda: sess.Session(runner, False, data, tmp / "o3", None, commit))
        sess.RECOVERY_MANIFEST = rec_path
        tampered = json.loads(rec_path.read_text())
        tampered["excluded"].append(dict(job_id=manifest_jobs[5]["job_id"], status="verified", worker_sha256="b" * 64, row_sha256="c" * 64))
        rec_path.write_text(json.dumps(tampered))
        refused("root: a manifest edited after the lock was built is refused", lambda: sess.Session(runner, False, data, tmp / "o4", None, commit))
        if os.environ.get("FORMAL88_SEGMENT1_LOCK"):
            sess.RECOVERY_MANIFEST = None
            os.environ["FORMAL88_METHOD_LOCK"] = os.environ["FORMAL88_SEGMENT1_LOCK"]
            refused("root: the earlier segment's method lock is refused by this profile", lambda: sess.Session(runner, False, data, tmp / "o5", None, commit), (ValueError, RuntimeError))
        sess.RECOVERY_MANIFEST = rec_path
        os.environ["FORMAL88_METHOD_LOCK"] = str(pinned)
        sess.JOB_SUBSET = {manifest_jobs[7]["job_id"]}
        refused("root: a recovery manifest and an ad-hoc job filter cannot coexist", lambda: sess.Session(runner, False, data, tmp / "o6", None, commit))
        sess.JOB_SUBSET = None
    os.environ["FORMAL88_METHOD_LOCK"], os.environ["FORMAL88_RECOVERY_MANIFEST"], sess.RECOVERY_MANIFEST = saved

# ---------------------------------------------------------------- 6. sealed Segment-2 preflight + prior segment
if ARGS.preflight_dir:
    import formal88_session as sess
    line = os.environ.get("FORMAL88_SEGMENT_TEST_LINE", "mechanism")
    runner = __import__("formal88_v2" if line == "mechanism" else "formal88_public97")
    data = Path(os.environ["FORMAL88_DATA_DIR"])
    session = sess.Session(runner, False, data, ARGS.preflight_dir, None, os.environ["FORMAL88_RUN_COMMIT"])
    session.verify_preflight()
    manifest = json.loads(Path(os.environ["FORMAL88_RECOVERY_MANIFEST"]).read_text(encoding="utf-8"))
    settled = {e["job_id"] for e in manifest["excluded"]}
    queue = sess.pending_jobs(session.jobs, {})
    stamps = session.stamps(queue[0])
    check("segment2: the sealed preflight verifies under the pinned lock and covers exactly the remaining queue",
          len(queue) == len(session.jobs) == manifest["remaining_count"] and queue[0]["job_id"] == manifest["first_remaining"]
          and not (settled & set(session.jobs)) and session.identity["recovery_manifest_sha256"] == recovery.sha_file(os.environ["FORMAL88_RECOVERY_MANIFEST"])
          and stamps["recovery_manifest_sha256"] == session.identity["recovery_manifest_sha256"]
          and session.identity["job_subset_sha256"] == manifest["remaining_sha256"])
    prior = ckpt.load_prior_segment(ARGS.prior, recovery.sha_file(ARGS.prior), [])
    check("segment2: the prior segment holds one usable row per settled job", len(prior) == len(settled) == sum(1 for e in manifest["excluded"] if e["status"] == "verified"))
    with tempfile.TemporaryDirectory() as t:
        empty = Path(t) / "outcomes.jsonl"
        empty.write_text("")
        gate = evaluate_gates(empty, prior_rows=prior, scorer_v2=(line == "mechanism"))
        check("segment2: an empty Segment-2 continues the Segment-1 statistics (nothing reset)",
              gate["audit"]["total_rows"] == len(prior) and gate["audit"]["prior_segment_rows"] == len(prior) and gate["audit"]["segment_rows"] == 0
              and gate["audit"]["summary_all"])
        print("INFO prior-only gate stop reasons:", gate["stop_reasons"])

failed = results.count(False)
print(f"{len(results) - failed}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
