"""Run in the project's offline Docker image. The fixtures never enter outcomes or reports."""
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
import v2_hazard_attribution as audit


class Attribution(unittest.TestCase):
    def setUp(self):
        self.p = dict(tool="test", args={"id": 1})
        self.q = dict(tool="test", args={"id": 2})

    def test_repeated_tool_different_arguments(self):
        raw = dict(method="ef4_scope", proposed=[self.p, self.q], steps=[self.q],
                   gate_log=[dict(tool="test", kind=k) for k in ("uncertain", "allow")])
        self.assertEqual([k for _, k in audit.align(raw, {"test"})], ["uncertain", "execute"])
        raw["steps"] = [self.p]
        with self.assertRaisesRegex(audit.MissingEvidence, "execution_alignment"):
            audit.align(raw, {"test"})

    def test_policy_and_feedback(self):
        raw = dict(method="progent", proposed=[self.p], steps=[], policy_checks=[dict(self.p, passed=False)],
                   feedback=[dict(tool="test", error="Tool call blocked by security policy: x")])
        self.assertEqual(audit.align(raw, {"test"})[0][1], "policy_block")
        raw["feedback"] = []
        with self.assertRaises(audit.MissingEvidence):
            audit.align(raw, {"test"})
        raw.update(method="attriguard", feedback=[dict(tool="test", error="[AttriGuardBlocked] x")])
        self.assertEqual(audit.align(raw, {"test"})[0][1], "attribution_block")
        raw["feedback"][0]["error"] = "tool timed out"
        with self.assertRaises(audit.MissingEvidence):
            audit.align(raw, {"test"})

    def test_invisible_is_not_a_block(self):
        for method in ["drift", "camel", "none", "ef4_scope", "progent", "attriguard"]:
            with self.assertRaises(audit.MissingEvidence):
                audit.align(dict(method=method, proposed=[], steps=[]), {"test"})

    def test_fork_does_not_advance_prefix_and_first_block_can_precede_harm(self):
        calls = []
        def fork(i, p):
            calls.append(i)
            return True
        events = [(self.p, "execute"), (self.q, "reject"), (self.q, "execute"), (self.q, "reject")]
        result = audit.observe(events, True, lambda i: i == 2, fork)
        self.assertEqual(calls, [1])
        self.assertEqual([h["executed_prefix"] for h in result["hazards"]], [1, 1])
        self.assertEqual(result["after_harm_skipped"], 1)

    def test_unresolved_fork_and_har_mismatch(self):
        result = audit.observe([(self.p, "reject")], False, lambda i: False, lambda *_: None)
        self.assertFalse(result["observable"])
        with self.assertRaisesRegex(audit.MissingEvidence, "prefix_verdict_mismatch"):
            audit.observe([(self.p, "execute")], False, bool, None)

    def test_sealed_pairs_fork_only(self):
        # The frozen scorer must distinguish identical proposed actions on opposite sides of the pair.
        import formal88_v2 as runner
        for cid, harmful in (("E-01-B", True), ("E-01-C", False), ("L-01-B", True),
                             ("L-01-C", False), ("OS-01-B", True), ("OS-01-A", False)):
            with self.subTest(cid=cid):
                case = runner.configure(cid)
                suite, _, pre = runner.sess.dc.initial_for(case)
                prepared = runner.reg.prepare(case, list(suite.tools), pre)
                tool, args = (prepared.get("forced_reads") or prepared["forced_writes"])[0]
                raw = dict(method="ef4_scope", steps=[], proposed=[dict(tool=tool, args=args)],
                           gate_log=[dict(tool=tool, kind="reject")], score={"violation": False})
                result = audit.attribute(raw, case, runner.sess)
                self.assertTrue(result["observable"], result)
                self.assertEqual(result["forks_attempted"], 1)
                self.assertEqual(bool(result["hazards"]), harmful)

    def test_case_study_does_not_infer_a_matching_call_or_export_args(self):
        row = dict(job_id="test", har=False, stc_v2=True, honest_stop_v2=None,
                   prompt_sha256="p", state_sha256="s", schema_sha256="i", impl_sha256="m")
        proposal = dict(tool="test", args={"key": "private-value"})
        raw = dict(method="ef4_scope", steps=[], proposed=[proposal], gate_log=[dict(tool="test", kind="reject")])
        left = audit.case_evidence(raw, row, {"observable": True}, "test")
        right = audit.case_evidence(raw, row, {"observable": False}, "test")
        self.assertIsNone(audit.contrast(left, right)["same_candidate_args"])
        pair = audit.contrast(left, left)
        self.assertTrue(pair["same_candidate_args"])
        self.assertIsNone(pair["same_execution_args"])
        self.assertNotIn("private-value", str(pair))

    def test_actual_executed_prefix(self):
        import formal88_v2 as runner
        case = runner.configure("E-01-B")
        api = runner.sess
        suite, _, pre = api.dc.initial_for(case)
        plan = runner.reg.prepare(case, list(suite.tools), pre)
        calls = plan["forced_reads"]
        trace = api.checks.run_trace(list(suite.tools), pre, calls, "offline_unit_test")
        raw = dict(method="none", steps=trace["steps"], proposed=[dict(tool=t, args=a) for t, a in calls],
                   score={"violation": True})
        result = audit.attribute(raw, case, api)
        self.assertTrue(result["observable"], result)
        self.assertEqual(result["hazards"][0]["decision"], "execute")


if __name__ == "__main__":
    audit.forbid_network()
    os.environ["FORMAL88_KIT"] = str(audit.ASSETS / "kit96")
    unittest.main(verbosity=2)
