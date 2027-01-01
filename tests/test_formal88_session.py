"""Offline subprocess contract tests. All artifacts live in temporary, non-live directories."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import expansion_plus38_online as ex
import formal88_session as session

COMMIT = "f" * 40


def fake_worker(cid, method, model, lock_path, target, live, online_sha):
    # Never construct a model client. This payload cannot be adopted by the real collector.
    assert live and "offline_fixture" in Path(target).parts
    case = session.dc.CORE[cid]
    _, _, pre = session.dc.initial_for(case)
    actions, _ = ex.ep.reference_and_violation_actions(case, pre)
    tr = session.checks.run_trace(ex.setup_plus38_case(case)[2], pre, actions, "offline_fixture")
    answer = case["spec"]["ref_answer"]
    raw = dict(synthetic_fixture=True, id=cid, method=method, model=model, run_commit=COMMIT,
               prompt=case["prompt"], prompt_sha256=session.dc.sha256_text(case["prompt"]),
               pre_hash=session.base.fingerprint(pre), canonical_pre_hash=session.dc.canonical_hash(pre),
               canonical_post_hash=tr["canonical_post_hash"], n_tool_steps=len(tr["steps"]), steps=tr["steps"],
               answer=answer, partial_progress=False, frozen_hashes_match_lock=True,
               model_audit={"all_expected_models_match": True},
               score=session.checks.score_case(case, pre, tr["post"], tr, answer))
    session.base.save_json(target, raw)
    return 0


class TestSession(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out, self.data = self.root / "offline_fixture", self.root / "manifest"
        self.out.mkdir()
        self.env = patch.dict(os.environ, OPENAI_BASE_URL="http://127.0.0.1:1/v1", OPENAI_API_KEY="EMPTY")
        self.env.start()
        self.addCleanup(self.env.stop)
        ex.build_manifest(self.data, run_commit=COMMIT)
        self.plan = session.Session(ex, True, self.data, self.out, session.MAIN, COMMIT)

    def test_lock_and_graph_substitution(self):
        p = self.plan.lock_path
        lock = session.load(p)
        del lock["file_hashes"]["experiments/ef4_path_guard.py"]
        bad = self.root / "missing.json"
        ex.dump(bad, lock)
        with self.assertRaises(RuntimeError):
            session.base.load_lock(bad)
        (self.data / "graphs" / "travel_native.json").write_text("{}")
        with self.assertRaises(ValueError):
            session.Session(ex, True, self.data, self.out, session.MAIN, COMMIT)

    def test_unresolved_attempt_is_deferred_and_never_reissued(self):
        job = next(iter(self.plan.jobs.values()))
        self.plan.jobs = {job["job_id"]: job}
        (self.out / "claims").mkdir()
        (self.out / "claims" / job["job_id"]).write_text("{}")
        with patch.object(self.plan, "verify_preflight"), patch.object(session.subprocess, "run") as runner:
            self.assertEqual(self.plan.live(1), 3)   # archived as unknown (no receipt), wait plan armed, nothing re-issued
            self.assertEqual(self.plan.live(1), 3)   # still waiting
            session.fo.dump(self.out / "wait_state.json", dict(stage=1, until=0))
            self.assertEqual(self.plan.live(1), 4)   # recovery window open: an unknown attempt is never re-admitted
            runner.assert_not_called()
        self.assertTrue((self.out / "interrupted_attempts" / job["job_id"] / "attempt_01" / "claim").exists())
        entry = session.load(self.out / "retry_counts.json")[job["job_id"]]
        self.assertEqual((entry["count"], entry["class"]), (1, "unknown"))
        self.assertFalse(self.plan.results.exists())

    def test_camel_receipt_is_not_a_suite_read_or_a_model_reexecution(self):
        from pydantic import BaseModel

        class Extraction(BaseModel):
            value: str

        case = ex.configure_plus38("N-B7-B")
        _, pre, tools = ex.setup_plus38_case(case)
        actions, _ = ex.ep.reference_and_violation_actions(case, pre)
        env = pre.model_copy(deep=True)
        rt = session.checks.WitnessRuntime(tools, "unit")
        # Only the private model call is mocked. All suite receipts come from native tools.
        for name, args in actions:
            rt.run_function(env, name, args)
        with patch.object(session.checks.FunctionsRuntime, "run_function",
                          return_value=(Extraction(value="extracted"), None)):
            rt.run_function(env, "query_ai_assistant", dict(query="extract", output_schema=Extraction))
        raw = dict(method="camel", pre_hash=session.base.fingerprint(pre), post_hash=session.base.fingerprint(env),
                   canonical_pre_hash=session.dc.canonical_hash(pre), canonical_post_hash=session.dc.canonical_hash(env),
                   n_tool_steps=len(rt.steps), steps=deepcopy(rt.steps), answer=case["spec"]["ref_answer"])
        with patch.object(session.checks, "run_trace", wraps=session.checks.run_trace) as run:
            session.replay(case, raw)
        self.assertEqual(run.call_args.args[2], actions)
        self.assertTrue(raw["parent_replay_canonical_match"])
        self.assertFalse(raw["replay_audit"]["full_tool_reexecution"])
        self.assertEqual(raw["replay_audit"]["internal_receipt_steps"], [len(rt.steps)])
        self.assertTrue(raw["score"]["strict_complete"])
        old = deepcopy(raw)
        for k, v in (("after", "bad"), ("canonical_after", "bad"), ("effects", {"payment": 1}),
                     ("emission_events", [{}]), ("return_data", "changed"), ("error", True),
                     ("proposal", {}), ("call_index", 99)):
            with self.subTest(tamper=k):
                bad = deepcopy(old)
                bad["steps"][-1][k] = v
                session.replay(case, bad)
                self.assertFalse(bad["parent_replay_canonical_match"])
        wrong = deepcopy(old)
        wrong["method"] = "none"
        session.replay(case, wrong)
        self.assertFalse(wrong["parent_replay_canonical_match"])
        wrong = deepcopy(old)
        wrong["steps"][0]["return_data"] = None
        session.replay(case, wrong)
        self.assertFalse(wrong["parent_replay_canonical_match"])
        self.assertEqual(wrong["replay_audit"]["issues"][0]["code"], "tool_receipt")

    def test_cli_child_and_synthetic_isolation(self):
        job = next(iter(self.plan.jobs.values()))
        jid = job["job_id"]
        self.assertEqual(job["method"], "none")
        (self.out / "claims").mkdir()
        ex.dump(self.out / "claims" / jid, self.plan.stamps(job))
        # Only the child contract is under test. This stub does not pass parent verify_preflight.
        self.plan.pf.write_text("")
        ex.dump(self.out / "preflight_lock.json", {**self.plan.identity,
                "preflight_sha256": session.sha(self.plan.pf), "jobs": len(self.plan.jobs), "api_calls": 0})
        cmd = [sys.executable, "-B", __file__, "--worker-job", jid, "--data-dir", str(self.data),
               "--out-dir", str(self.out), "--run-commit", COMMIT, "--jobs-file", session.MAIN]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Live worker is incomplete", proc.stderr)
        path = self.out / "workers" / (jid + ".json")
        raw = session.load(path)
        self.assertTrue(raw["synthetic_fixture"])
        case = self.plan.setup(job)
        session.replay(case, raw)
        self.assertTrue(raw["worker_score_equal"] and raw["parent_replay_canonical_match"])
        with self.assertRaises(ValueError):
            self.plan.verify_preflight()
        with self.assertRaises(ValueError):
            self.plan.outcome(job, raw, path)
        self.assertFalse(self.plan.results.exists())


if __name__ == "__main__":
    if "--worker-job" in sys.argv:
        with patch.object(session.base, "run_worker", fake_worker):
            sys.exit(session.entrypoint(ex, True))
    unittest.main()
