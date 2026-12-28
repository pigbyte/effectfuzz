"""Temporary claims and synthetic receipts. No model invocation or real job reservation."""
from copy import deepcopy
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import recover as r
import test_resume


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        test_resume.RecoveryTests.setUp(self)
        env = patch.dict(os.environ, CP252_CONTROLLER_COMMIT=r.BASE_CONTROL,
                         CP256_CONTROLLER_COMMIT="c" * 40)
        env.start()
        self.addCleanup(env.stop)
        r.old.audit(self.s, "seal")
        self.previous = self.root / r.old.RECEIPT
        self.original = self.previous.read_bytes()
        for jid, tool in r.NEW.items():
            stamp = self.s.stamps(self.jobs[jid])
            (self.root / "claims" / jid).write_text(json.dumps(stamp))
            (self.root / "claims" / (jid + ".started")).touch()
            (self.root / "failed_attempts" / (jid + ".json")).write_text(json.dumps(dict(stamp, failure="exit_1")))
            raw = deepcopy(self.raw)
            raw.update(stamp)
            raw["steps"][0]["tool"] = tool
            (self.root / "workers" / (jid + ".json")).write_text(json.dumps(raw))
        witness = patch("verify.verify_offline", return_value=dict(passed=True, api_calls=0))
        self.verify = witness.start()
        self.addCleanup(witness.stop)

    def test_native_call_is_not_the_configure_closure(self):
        for cid in ("X-C35-A", "X-C25-A", "X-C26-D", "X-C30-B", "X-C36-B"):
            r.fo.configure(cid)
            self.assertIs(r.fo.base.d.score_case, r.frozen.checks.score_case)
            self.assertIsNot(r.fo.base.d.score_case, r.NATIVE)
            self.assertIs(r.PILOT.d.score_case, r.NATIVE)
            self.assertIs(r.PILOT.d.run_trace, r.fo.d.run_trace)

    def test_two_seals_no_overwrite_no_retry(self):
        with self.assertRaisesRegex(ValueError, "Offline Seal"):
            r.audit(self.s, "live")
        ids, n, _ = r.audit(self.s, "seal")
        self.assertEqual((n, len(ids), ids[n:]), (252, 1052, self.ids[256:]))
        receipt = r.load(self.root / r.SEAL)
        self.assertEqual([x["job_id"] for x in receipt["interruptions"]], self.ids[252:256])
        self.assertTrue(all(x[k] is None for x in receipt["interruptions"] for k in ("har", "stc", "honest_stop")))
        with self.assertRaises(ValueError):
            r.audit(self.s, "seal")
        self.assertEqual(self.previous.read_bytes(), self.original)
        with self.assertRaises(ValueError):
            r.child(self.s, self.ids[255])
        self.previous.write_bytes(self.original + b" ")
        with self.assertRaisesRegex(ValueError, "Stale routing"):
            r.audit(self.s, "live")

    def test_prefix_and_new_partial_are_immutable(self):
        r.audit(self.s, "seal")
        new = self.root / "workers" / (self.ids[255] + ".json")
        raw = r.load(new)
        raw["steps"][0]["after"] = "changed"
        with patch.object(r, "load", side_effect=lambda p: raw if p == new else r.old.load(p)):
            with self.assertRaisesRegex(ValueError, "Partial trace"):
                r.audit(self.s, "live")
        new.write_bytes(new.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "Stale routing"):
            r.audit(self.s, "live")
        self.s.results.write_bytes(b'{"changed":true}\n' * 252)
        with self.assertRaisesRegex(ValueError, "Original CP252"):
            r.audit(self.s, "live")

    def test_no_fifth_exception_or_new_pending_claim(self):
        r.audit(self.s, "seal")
        (self.root / "failed_attempts" / "other.json").touch()
        with self.assertRaisesRegex(ValueError, "Unexpected or missing"):
            r.audit(self.s, "live")
        (self.root / "claims" / self.ids[256]).touch()
        with self.assertRaisesRegex(ValueError, "Unresolved attempt"):
            r.audit(self.s, "live")

    def test_no_live_after_failed_or_changed_gate(self):
        self.verify.return_value = {"passed": False}
        with self.assertRaisesRegex(ValueError, "Offline gate"):
            r.audit(self.s, "seal")
        self.assertFalse((self.root / r.SEAL).exists())
        self.gate.return_value = {"passed": False, "stop_reasons": ["test"]}
        with self.assertRaisesRegex(ValueError, "Checkpoint"):
            r.audit(self.s, "check")

    def test_original_launch_uses_fixed_child_and_only_eight(self):
        ids, n, _ = r.audit(self.s, "seal")
        self.assertEqual([r.bounded_limit(i, 60) for i in (252, 259, 260, 1050)], [8, 1, 60, 2])
        issued = []

        def fake(cmd, **kwargs):
            jid = cmd[cmd.index("--worker-job") + 1]
            self.assertEqual(Path(cmd[2]).resolve(), Path(r.__file__).resolve())
            self.assertEqual(kwargs["timeout"], 1200)
            self.assertIn(jid, self.ids[256:264])
            issued.append(jid)
            (self.root / "workers" / (jid + ".json")).write_text("{}")
            return SimpleNamespace(returncode=0)

        with patch.object(r.frozen.subprocess, "run", side_effect=fake), \
                patch("formal88_supervised_run.evaluate_gates", return_value={"passed": True, "stop_reasons": []}), \
                patch.dict(os.environ, OPENAI_BASE_URL="http://127.0.0.1:1"), \
                patch.object(r.sys, "stdin", io.StringIO("offline-test-only\n")):
            r.dispatch(self.s, ids, r.bounded_limit(n, 60))
        self.assertCountEqual(issued, self.ids[256:264])
        self.assertEqual(len(self.jobs), 1056)
        self.assertEqual([v["job_id"] for v in r.frozen.records(self.s.results)[252:]], self.ids[256:264])

    def test_child_proof_before_orphan_recovery(self):
        r.audit(self.s, "seal")
        jid = self.ids[256]
        worker = self.root / "workers" / (jid + ".json")
        (self.root / "claims" / jid).write_text(json.dumps(self.s.stamps(self.jobs[jid])))

        def fake_child(reserved):
            self.assertEqual(reserved, jid)
            (self.root / "claims" / (jid + ".started")).touch()
            worker.write_text("{}")
        self.s.child = fake_child
        r.child(self.s, jid)
        r.audit(self.s, "live")
        with self.assertRaisesRegex(ValueError, "Already issued"):
            r.child(self.s, jid)
        worker.write_text('{"altered":true}')
        with self.assertRaisesRegex(ValueError, "routing provenance"):
            r.audit(self.s, "live")


if __name__ == "__main__":
    unittest.main(verbosity=2)
