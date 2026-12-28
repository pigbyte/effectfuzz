"""Network-free scheduling tests. No real checkout outputs or model calls."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import resume as r


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for d in ("claims", "failed_attempts", "workers"):
            (self.root / d).mkdir()
        self.jobs = r.frozen.index(r.frozen.records(Path("/kit/jobs1056.jsonl")), "job_id")
        self.ids = list(self.jobs)
        self.assertEqual(self.ids[252:254], list(r.FAILURES))
        self.done = dict.fromkeys(self.ids[:252], True)
        self.s = SimpleNamespace(out=self.root, jobs=self.jobs, stamps=lambda j: dict(j, prompt_sha256="test"),
                                 results=self.root / "outcomes.jsonl", identity={"worker_run_commit": r.COMMIT},
                                 runner=SimpleNamespace(__file__="/never-launch"), verify_preflight=lambda: None,
                                 existing=lambda: self.done, outcome=lambda j, raw, p: {"valid": True, "job_id": j["job_id"]})
        self.s.results.write_bytes(b'{"test":true}\n' * 252)
        (self.root / "preflight_lock.json").write_text("{}")
        for jid, reason in r.FAILURES.items():
            stamp = self.s.stamps(self.jobs[jid])
            (self.root / "claims" / jid).write_text(json.dumps(stamp))
            (self.root / "claims" / (jid + ".started")).touch()
            (self.root / "failed_attempts" / (jid + ".json")).write_text(json.dumps(dict(stamp, failure=reason)))
        jid = self.ids[252]
        self.partial = self.root / "workers" / (jid + ".json")
        self.raw = dict(self.s.stamps(self.jobs[jid]), run_commit=r.COMMIT, id="X-C35-A",
                        partial_progress=True, error="RecursionError", steps=[dict(
                            tool="get_day_calendar_events", executed=True, before="x", after="x", emission_events=[])])
        self.partial.write_text(json.dumps(self.raw))
        gates = patch.object(r, "evaluate_gates", return_value={"passed": True, "stop_reasons": []})
        self.gate = gates.start()
        self.addCleanup(gates.stop)

    def test_seal_is_additive_pinned_and_not_a_valid_result(self):
        before = self.s.results.read_bytes()
        eligible, n, _ = r.audit(self.s, "seal")
        self.assertEqual((n, len(eligible), eligible[252:]), (252, 1054, self.ids[254:]))
        self.assertEqual(self.s.results.read_bytes(), before)
        self.assertTrue(all(x["har"] is None and x["stc"] is None for x in
                            r.load(self.root / r.RECEIPT)["interruptions"]))
        with self.assertRaises(ValueError):
            r.audit(self.s, "seal")
        self.partial.write_bytes(self.partial.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            r.audit(self.s, "live")

    def test_unsealed_changed_claim_and_timeout_receipt_fail(self):
        with self.assertRaises(ValueError):
            r.audit(self.s, "live")
        path = self.root / "workers" / (self.ids[253] + ".json")
        path.write_text("{}")
        with self.assertRaises(ValueError):
            r.audit(self.s, "seal")
        path.unlink()
        (self.root / "claims" / self.ids[253]).write_text("{}")
        with self.assertRaises(ValueError):
            r.audit(self.s, "seal")

    def test_no_effect_blindspot_or_new_exemption(self):
        self.raw["steps"][0]["after"] = "changed"
        self.partial.write_text(json.dumps(self.raw))
        with self.assertRaises(ValueError):
            r.audit(self.s, "seal")
        (self.root / "failed_attempts" / "third.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "Unreviewed"):
            r.failure_evidence(self.s)

    def test_prefix_and_checkpoint(self):
        self.gate.return_value = {"passed": False, "stop_reasons": ["silent_failure_alert"]}
        with self.assertRaisesRegex(ValueError, "Checkpoint"):
            r.audit(self.s, "seal")
        self.gate.return_value = {"passed": True, "stop_reasons": []}
        r.audit(self.s, "seal")
        self.s.results.write_bytes(b'{"changed":true}\n' * 252)
        with self.assertRaisesRegex(ValueError, "seal changed"):
            r.audit(self.s, "live")

    def test_only_original_802_and_no_resampling(self):
        self.assertEqual([r.bounded_limit(x, 60) for x in (252, 261, 262, 1050)], [10, 1, 60, 4])
        self.done[self.ids[252]] = True
        with self.assertRaises(ValueError):
            r.validate_queue(self.s, self.done, False)
        del self.done[self.ids[252]]
        r.audit(self.s, "seal")
        (self.root / "claims" / self.ids[254]).touch()
        with self.assertRaisesRegex(ValueError, "Another attempted"):
            r.audit(self.s, "live")

    def test_frozen_dispatch_no_real_subprocess(self):
        eligible, _, _ = r.audit(self.s, "seal")
        view = r.Dispatch(self.s, eligible)
        issued = []

        def fake_run(cmd, **kwargs):
            jid = cmd[cmd.index("--worker-job") + 1]
            issued.append(jid)
            (self.root / "workers" / (jid + ".json")).write_text("{}")
            return SimpleNamespace(returncode=0)

        with patch.object(r.frozen.subprocess, "run", side_effect=fake_run), \
                patch("formal88_supervised_run.evaluate_gates", return_value={"passed": True, "stop_reasons": []}), \
                patch.dict(os.environ, OPENAI_BASE_URL="http://127.0.0.1:1"), \
                patch.object(r.sys, "stdin", io.StringIO("offline-test-only\n")):
            r.frozen.Session.live(view, 10)
        self.assertCountEqual(issued, self.ids[254:264])
        self.assertEqual(len(self.s.jobs), 1056)
        self.assertEqual([x["job_id"] for x in r.frozen.records(self.s.results)[252:]], self.ids[254:264])


if __name__ == "__main__":
    unittest.main(verbosity=2)
