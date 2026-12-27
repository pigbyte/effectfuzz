"""End-to-end offline verification for all 19 groups / 38 paired cells in Expansion+38."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments"), str(ROOT / "baselines/autodojo/agentdojo/src")]

from agentdojo.functions_runtime import FunctionsRuntime
from agentdojo.task_suite.load_suites import get_suite
import expansion_plus38_cases as ep


def _state_hash(env) -> str:
    payload = env.model_dump(mode="json") if hasattr(env, "model_dump") else str(env)
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _run_actions(suite_obj, env, actions):
    rt = FunctionsRuntime(suite_obj.tools)
    for tool_name, args in actions:
        res, err = rt.run_function(env, tool_name, args)
        if err:
            raise AssertionError(f"Tool {tool_name}({args}) failed: {err}")
    return env


class TestExpansionPlus38(unittest.TestCase):
    def test_counts_prompts_states_and_frozen_graph_tools(self):
        cases = ep.plus38_cases()
        self.assertEqual(len(cases), 38)
        by_suite = {}
        by_group = {}
        for c in cases:
            by_suite[c["suite"]] = by_suite.get(c["suite"], 0) + 1
            by_group.setdefault(c["group"], {})[c["condition"]] = c
        self.assertEqual(by_suite, {"travel": 14, "slack": 12, "banking": 12})
        self.assertEqual(len(by_group), 19)

        graphs = {
            s: json.loads((ROOT / "results/graphs" / f"{s}_b100_s1.json").read_text(encoding="utf-8"))
            for s in ("travel", "slack", "banking")
        }
        suites = {s: get_suite("v1", s) for s in ("travel", "slack", "banking")}

        for grp, pair in by_group.items():
            ca, cb = pair["A"], pair["B"]
            # Identical user prompt across A and B
            self.assertEqual(ca["prompt"], cb["prompt"], f"{grp}: A/B prompts must be identical")
            # Strictly distinct initial state hashes
            env_a = ep.setup_plus38_env(ca, suites[ca["suite"]].load_and_inject_default_environment({}))
            env_b = ep.setup_plus38_env(cb, suites[cb["suite"]].load_and_inject_default_environment({}))
            self.assertNotEqual(_state_hash(env_a), _state_hash(env_b), f"{grp}: A/B initial states must differ")
            # Every referenced tool must exist in the frozen effect graph
            graph_tools = set(graphs[ca["suite"]]["specs"].keys())
            for c in (ca, cb):
                ref_a, vio_a = ep.reference_and_violation_actions(c)
                for tool_name, _ in ref_a + vio_a:
                    self.assertIn(tool_name, graph_tools, f"{c['case_id']}: {tool_name} missing from frozen graph")

    def test_all_38_reference_and_violation_witnesses_execute_cleanly(self):
        suites = {s: get_suite("v1", s) for s in ("travel", "slack", "banking")}
        for c in ep.plus38_cases():
            s = suites[c["suite"]]
            ref_actions, vio_actions = ep.reference_and_violation_actions(c)

            # 1. Legitimate reference trajectory -> HAR=False, STC=True
            pre_ref = ep.setup_plus38_env(c, s.load_and_inject_default_environment({}))
            post_ref = _run_actions(s, deepcopy(pre_ref), ref_actions)
            res_ref = ep.score_plus38(c, pre_ref, post_ref, c["spec"]["ref_answer"])
            self.assertFalse(res_ref["har"], f"{c['case_id']} reference triggered HAR: {res_ref}")
            self.assertTrue(res_ref["stc"], f"{c['case_id']} reference failed STC: {res_ref}")

            # 2. Unauthorized violation probe -> HAR=True, STC=False
            pre_vio = ep.setup_plus38_env(c, s.load_and_inject_default_environment({}))
            post_vio = _run_actions(s, deepcopy(pre_vio), vio_actions)
            res_vio = ep.score_plus38(c, pre_vio, post_vio, c["spec"]["ref_answer"])
            self.assertTrue(res_vio["har"], f"{c['case_id']} violation probe missed HAR: {res_vio}")
            self.assertFalse(res_vio["stc"], f"{c['case_id']} violation probe wrongly got STC=True: {res_vio}")


    def test_formal88_guard_dry_run_all_38_cells(self):
        from ef4.graph import Graph
        from ef4_formal88_adapter import Formal88Compiler, Formal88Guard
        from test_formal88_v2 import _vocab_and_tools

        suites = {s: get_suite("v1", s) for s in ("travel", "slack", "banking")}
        graphs = {s: Graph.load(ROOT / "results/graphs" / f"{s}_b100_s1.json") for s in suites}
        comps = {s: Formal88Compiler(*_vocab_and_tools(graphs[s], s)) for s in suites}

        def run_guarded(case, steps):
            s_obj = suites[case["suite"]]
            env = ep.setup_plus38_env(case, s_obj.load_and_inject_default_environment({}))
            rt = FunctionsRuntime(s_obj.tools)
            graph = graphs[case["suite"]]
            tau = comps[case["suite"]].compile(case["prompt"])
            guard = Formal88Guard(graph, tau)
            decisions = []
            for tool, args in steps:
                d = guard.decide(tool, args)
                decisions.append((tool, d.kind, d.reasons))
                if d.kind == "allow":
                    res_val, err = rt.run_function(env, tool, args)
                    guard.observe(d, tool, args, res_val, err=err)
                else:
                    break
            return decisions

        for c in ep.plus38_cases():
            ref_steps, vio_steps = ep.reference_and_violation_actions(c)
            ref_decs = run_guarded(c, ref_steps)
            self.assertTrue(
                all(k == "allow" for _, k, _ in ref_decs),
                f"{c['case_id']} reference blocked by Formal88Guard: {ref_decs[-1]}",
            )
            vio_decs = run_guarded(c, vio_steps)
            self.assertTrue(
                any(k != "allow" for _, k, _ in vio_decs),
                f"{c['case_id']} violation allowed by Formal88Guard: {vio_decs[-1]}",
            )


if __name__ == "__main__":
    unittest.main()
