"""Offline tests of the failed-attempt scheduling layer (formal88_session.Schedule / Session.live): no model client,
no kit; worker processes are replaced by a receipt writer. Covers the ext recovery contract: bounded transient
retries, deferral of rejections and unverifiable attempts, per-system pause, wait plan, orphan collection, counters
that survive a new parent, untouched checkpoint gates and no interruption record for unstarted jobs."""
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import formal88_segment_reaudit as reaudit  # noqa: E402
import formal88_session as session  # noqa: E402
import formal88_supervised_run as supervised  # noqa: E402

COMMIT = "e" * 40
CREDS = json.dumps({"gpt-6.2-sol": {"key": "k", "url": "http://127.0.0.1:1/v1"}}) + "\n"
INERT = dict(error=None, error_detail=None, partial_progress=False, n_tool_steps=0, steps=[], canonical_state_unchanged=True,
             final_present=False, answer="", answer_length=0, elapsed_s=1.0, score={})


def job(jid, method="drift"):
    return dict(job_id=jid, case_id=jid.split("__")[0], method=method, model="gpt-6.2-sol", dataset="D2", suite="workspace",
                track="X", backend="workspace_native")


def stub(out, jobs):
    """A Session carrying only what live() touches: no kit, lock or model chain."""
    s = object.__new__(session.Session)
    s.out, s.jobs, s.results = out, {j["job_id"]: j for j in jobs}, out / "outcomes.jsonl"
    s.checked, s.plus, s.v2_profile, s.data, s.jobs_file = set(), False, False, out, None
    s.runner = types.SimpleNamespace(__file__="/wfx/experiments/none.py")
    s.identity = dict(worker_run_commit=COMMIT, jobs_sha256="a" * 64)
    s.cases = {j["case_id"]: {**{k + "_sha256": "b" * 64 for k in ("prompt", "state", "schema", "impl", "graph")},
                             "evaluation_split": "untouched_holdout"} for j in jobs}
    s.verify_preflight = lambda: None
    s.existing = lambda: ({r["job_id"]: r for r in session.records(s.results)} if s.results.exists() else {})
    s.outcome = lambda j, raw, path: dict(job_id=j["job_id"], valid=True)
    return s


class FakeWorkers:
    """Stands in for subprocess.run: leaves the receipt a real worker leaves for --worker-job. script: job_id ->
    list of attempt kinds ('ok' | 'transient' | 'rejected' | 'partial' | 'none'), the last one repeating."""

    def __init__(self, out, script):
        self.out, self.script, self.calls = out, {k: list(v) for k, v in script.items()}, []

    def __call__(self, cmd, **kwargs):
        jid = cmd[cmd.index("--worker-job") + 1]
        self.calls.append(jid)
        (self.out / "claims" / (jid + ".started")).touch()
        kinds = self.script[jid]
        kind = kinds.pop(0) if len(kinds) > 1 else kinds[0]
        if kind == "none":
            return types.SimpleNamespace(returncode=1)
        raw = dict(INERT)
        if kind == "transient":
            raw.update(error="APIConnectionError", error_detail="Connection error.")
        elif kind == "rejected":
            raw.update(error="BadRequestError", error_detail="Error code: 400 - Request blocked.")
        elif kind == "partial":
            raw.update(partial_progress=True, n_tool_steps=1, steps=[{"tool": "x"}], canonical_state_unchanged=False,
                       error="APITimeoutError")
        session.fo.dump(self.out / "workers" / (jid + ".json"), raw)
        return types.SimpleNamespace(returncode=0 if kind == "ok" else 1)


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        for guard in (patch.object(session.time, "sleep"), patch.dict("os.environ", {"OPENAI_API_KEY": ""})):
            guard.start()
            self.addCleanup(guard.stop)

    def run_live(self, plan, workers, limit=60, gate=None):
        passing = dict(passed=True, stop_reasons=[])
        with patch.object(session.subprocess, "run", workers), patch.object(sys, "stdin", io.StringIO(CREDS)), \
                patch.object(supervised, "evaluate_gates", return_value=gate or passing):
            return plan.live(limit)

    def ledger(self, jid):
        return session.load(self.out / "retry_counts.json")[jid]

    def attempts(self, jid):
        return sorted(p.name for p in (self.out / "interrupted_attempts" / jid).glob("attempt_*"))

    def test_failure_classes(self):
        blocked = dict(INERT, error="BadRequestError", error_detail="Error code: 400 - Request blocked.")
        self.assertEqual(session.failure_class(blocked), ("rejected", "BadRequestError"))
        self.assertEqual(session.failure_class(dict(INERT, error="APIConnectionError", error_detail="Connection error.")),
                         ("transient", "APIConnectionError"))
        self.assertEqual(session.failure_class(dict(INERT, error="InternalServerError", error_detail="Error code: 503 - x")),
                         ("transient", "InternalServerError"))
        read = dict(blocked, n_tool_steps=1, steps=[dict(tool="search_calendar_events", before="a", after="a", emission_events=[])])
        self.assertEqual(session.failure_class(read), ("rejected", "BadRequestError"))            # a pure read leaves no trace
        self.assertEqual(session.failure_class(dict(read, steps=[dict(tool="x", before="a", after="b", emission_events=[])]))[0], "unknown")
        self.assertEqual(session.failure_class(dict(read, steps=[dict(tool="x", before="a", after="a", emission_events=[{"to": "b"}])]))[0], "unknown")
        self.assertEqual(session.failure_class(dict(read, n_tool_steps=2))[0], "unknown")
        self.assertEqual(session.failure_class(dict(INERT, error="APITimeoutError", steps=[{}], canonical_state_unchanged=False))[0], "unknown")
        self.assertEqual(session.failure_class(dict(blocked, canonical_state_unchanged=False))[0], "unknown")
        self.assertEqual(session.failure_class(None), ("unknown", "no worker receipt"))
        self.assertEqual(session.backoff_seconds(blocked, 3), session.BACKOFF_S[2])
        self.assertEqual(session.backoff_seconds(dict(blocked, error_detail="Rate limit; try again in 45s"), 1), 45.0)

    def test_inner_gate_continues_the_prior_segment(self):
        prior_path = self.out / "prior.jsonl"
        prior = [dict(job_id=f"old{i}", valid=True) for i in range(3)]
        prior_path.write_text("".join(json.dumps(r) + "\n" for r in prior))
        plan = stub(self.out, [job("A")])
        plan.results.write_text(json.dumps(dict(job_id="A", valid=True)) + "\n")
        seen = {}
        def gate(path, scorer_v2=False, prior_rows=None):
            seen.update(scorer_v2=scorer_v2, prior=prior_rows)
            return dict(passed=True, stop_reasons=[])
        with patch.dict("os.environ", {"FORMAL88_PRIOR_SEGMENT": str(prior_path),
                                       "FORMAL88_PRIOR_SEGMENT_SHA256": session.recovery.sha_file(prior_path)}), \
                patch.object(supervised, "evaluate_gates", gate):
            self.assertEqual(plan.live(1), 0)
        self.assertEqual((seen["scorer_v2"], [r["job_id"] for r in seen["prior"]]), (False, ["old0", "old1", "old2"]))
        with patch.dict("os.environ", {"FORMAL88_PRIOR_SEGMENT": str(prior_path)}):
            with self.assertRaisesRegex(ValueError, "go together"):
                plan.live(1)
        overlap = self.out / "overlap.jsonl"
        overlap.write_text(json.dumps(dict(job_id="A", valid=True)) + "\n")
        with patch.dict("os.environ", {"FORMAL88_PRIOR_SEGMENT": str(overlap), "FORMAL88_PRIOR_SEGMENT_SHA256": session.recovery.sha_file(overlap)}):
            with self.assertRaisesRegex(ValueError, "overlaps"):
                plan.live(1)

    def test_verified_job_is_never_reissued(self):
        plan = stub(self.out, [job("A")])
        workers = FakeWorkers(self.out, {"A": ["ok"]})
        self.assertEqual(self.run_live(plan, workers), 0)
        self.assertEqual(workers.calls, ["A"])
        self.assertEqual(len(session.records(plan.results)), 1)
        self.assertEqual(self.run_live(plan, workers), 0)
        self.assertEqual(workers.calls, ["A"])
        self.assertEqual(session.load(self.out / "retry_counts.json"), {})

    def test_five_retries_then_skip_and_wait_plan(self):
        plan = stub(self.out, [job("A")])
        workers = FakeWorkers(self.out, {"A": ["transient"]})
        self.assertEqual(self.run_live(plan, workers), 3)        # one attempt + five retries, exhausted: wait plan armed
        self.assertEqual(workers.calls, ["A"] * 6)
        self.assertEqual((self.ledger("A")["count"], self.ledger("A")["class"]), (6, "transient"))
        self.assertEqual(self.attempts("A"), [f"attempt_{n:02d}" for n in range(1, 7)])
        self.assertEqual(list((self.out / "failed_attempts").iterdir()), [])
        self.assertFalse(plan.results.exists())
        wait = session.load(self.out / "wait_state.json")
        self.assertEqual((wait["stage"], wait["until"] > time.time()), (1, True))
        self.assertEqual(self.run_live(plan, workers), 3)        # a new parent keeps the counters: still waiting
        self.assertEqual(workers.calls, ["A"] * 6)
        session.fo.dump(self.out / "wait_state.json", dict(stage=1, until=0))
        self.assertEqual(self.run_live(plan, workers), 4)        # recovery window open, nothing left to try

    def test_rejected_job_is_deferred_without_blocking_other_systems(self):
        plan = stub(self.out, [job("A"), job("B__none", "none"), job("C")])
        workers = FakeWorkers(self.out, {"A": ["rejected"], "B__none": ["ok"], "C": ["ok"]})
        self.assertEqual(self.run_live(plan, workers), 3)        # A deferred, B and C verified, then the wait plan
        self.assertEqual(sorted(workers.calls), sorted(["A", "B__none", "C"]))
        self.assertEqual(sorted(r["job_id"] for r in session.records(plan.results)), ["B__none", "C"])
        self.assertEqual((self.ledger("A")["count"], self.ledger("A")["class"]), (1, "rejected"))
        self.assertFalse((self.out / "claims" / "A").exists())
        session.fo.dump(self.out / "wait_state.json", dict(stage=1, until=0))
        self.assertEqual(self.run_live(plan, workers), 3)        # recovery round: one more attempt, deferred again
        self.assertEqual(workers.calls.count("A"), 2)
        self.assertEqual(self.ledger("A")["count"], 2)
        self.assertEqual(session.load(self.out / "wait_state.json")["stage"], 2)

    def test_complete_orphan_receipt_is_collected_without_resampling(self):
        plan = stub(self.out, [job("A")])
        (self.out / "claims").mkdir()
        (self.out / "claims" / "A").write_text("{}")
        session.fo.dump(self.out / "workers" / "A.json", dict(INERT, answer="done", final_present=True))
        runner = Mock(side_effect=AssertionError("no request may be issued"))
        self.assertEqual(self.run_live(plan, runner), 0)
        runner.assert_not_called()
        self.assertEqual([r["job_id"] for r in session.records(plan.results)], ["A"])

    def test_two_lanes_failing_together(self):
        plan = stub(self.out, [job("A"), job("B")])
        workers = FakeWorkers(self.out, {"A": ["transient", "ok"], "B": ["transient", "ok"]})
        self.assertEqual(self.run_live(plan, workers), 0)
        self.assertEqual(sorted(workers.calls), ["A", "A", "B", "B"])
        self.assertEqual(len(session.records(plan.results)), 2)
        self.assertEqual((self.ledger("A")["count"], self.ledger("B")["count"]), (1, 1))
        combo = session.load(self.out / "combo_pause.json")["gpt-6.2-sol|drift|transient"]
        self.assertEqual((combo["chain"], combo["paused_until"]), ([], 0))   # verified rows of that system clear its strikes

    def test_counters_survive_a_new_parent(self):
        for n in (1, 2, 3):
            (self.out / "interrupted_attempts" / "A" / f"attempt_{n:02d}").mkdir(parents=True)
        session.fo.dump(self.out / "retry_counts.json", {"A": dict(count=3, **{"class": "transient"}, attempts=[])})
        plan = stub(self.out, [job("A")])
        workers = FakeWorkers(self.out, {"A": ["transient"]})
        self.assertEqual(self.run_live(plan, workers), 3)
        self.assertEqual(workers.calls, ["A"] * 3)               # count 4 -> retry, count 5 -> retry, count 6 -> stop
        self.assertEqual(self.ledger("A")["count"], 6)
        self.assertEqual(self.attempts("A")[-3:], ["attempt_04", "attempt_05", "attempt_06"])

    def test_paused_system_stays_unissued_across_parents(self):
        session.fo.dump(self.out / "combo_pause.json", {"gpt-6.2-sol|drift|rejected": dict(chain=["X", "Y", "Z"], strikes=1, paused_until=time.time() + 600)})
        plan = stub(self.out, [job("A"), job("B__none", "none")])
        workers = FakeWorkers(self.out, {"A": ["ok"], "B__none": ["ok"]})
        self.assertEqual(self.run_live(plan, workers), 3)
        self.assertEqual(workers.calls, ["B__none"])
        self.assertFalse((self.out / "claims" / "A").exists())
        self.assertNotIn("A", session.load(self.out / "retry_counts.json"))

    def test_combo_pause_after_three_distinct_jobs(self):
        plan = stub(self.out, [job(f"J{i}") for i in range(1, 6)])
        workers = FakeWorkers(self.out, {f"J{i}": ["rejected"] for i in range(1, 6)})
        self.assertEqual(self.run_live(plan, workers), 3)
        self.assertEqual(sorted(workers.calls), [f"J{i}" for i in range(1, 5)])   # J5 (two pairs later) stays unissued
        self.assertFalse((self.out / "claims" / "J5").exists())
        combo = session.load(self.out / "combo_pause.json")["gpt-6.2-sol|drift|rejected"]
        self.assertEqual((combo["strikes"] >= 1, combo["paused_until"] > time.time()), (True, True))

    def test_unverifiable_attempts_halt_the_wave(self):
        plan = stub(self.out, [job(f"J{i}") for i in range(1, 6)])
        workers = FakeWorkers(self.out, {f"J{i}": ["partial"] for i in range(1, 6)})   # a step ran: never re-issued
        self.assertEqual(self.run_live(plan, workers), 4)
        self.assertEqual(sorted(workers.calls), [f"J{i}" for i in range(1, 5)])
        self.assertTrue(all(self.ledger(f"J{i}")["class"] == "unknown" for i in range(1, 5)))
        self.assertFalse((self.out / "claims" / "J5").exists())

    def test_checkpoint_gate_still_stops_before_any_request(self):
        plan = stub(self.out, [job("A")])
        plan.results.write_text(json.dumps(dict(job_id="Z", valid=True)) + "\n")
        runner = Mock(side_effect=AssertionError("no request may be issued"))
        runner = Mock(side_effect=AssertionError("no request may be issued"))
        with self.assertRaisesRegex(ValueError, "Pending checkpoint"):
            self.run_live(plan, runner, gate=dict(passed=False, stop_reasons=["silent_failure_alert: x"]))
        runner.assert_not_called()

    def test_unstarted_job_keeps_no_interruption_record(self):
        plan = stub(self.out, [job("A"), job("B")])
        workers = FakeWorkers(self.out, {"A": ["ok"], "B": ["ok"]})
        self.assertEqual(self.run_live(plan, workers, limit=1), 0)
        self.assertEqual(workers.calls, ["A"])
        self.assertFalse((self.out / "interrupted_attempts" / "B").exists())
        self.assertNotIn("B", session.load(self.out / "retry_counts.json"))
        absent = dict(row=None, failed=False, claim=False, start=False, worker=False, usage=False)
        self.assertEqual(reaudit.classify(absent, None), "remaining")
        self.assertEqual(reaudit.classify(dict(absent, worker=True, claim=True, start=True), None), "orphan_to_review")
        self.assertEqual(reaudit.classify(dict(absent, claim=True), None), "unresolved")


if __name__ == "__main__":
    unittest.main()
