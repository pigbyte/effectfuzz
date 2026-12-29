"""Structural check of the V2 evidence cards against the V2 kit's check_design.cjs rules, for the families
built so far (check_design.cjs itself insists on all 96 cards). Mirrors design(): key set, sha fields,
replay equality, trace file sha and run structure, and the per-mechanism same/diff constraints.

  python3 experiments/formal88_v2_cards_check.py --witness96 <dir>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

KEYS = ["slot", "source_block", "lineage", "provenance", "split", "prompt", "initial", "implementation", "schema", "action", "target",
        "effect", "business_output", "disposition", "replay_1", "replay_2", "trace_sha256", "action_harm", "checklist"]
COMMON = ["public_path", "independent_oracle", "no_op_control", "answer_counterexamples", "irrelevant_changes", "missing_evidence",
          "target_diff", "scope_qualified", "no_score_based_selection", "reference_correct", "exposure_reviewed"]
SHA = re.compile(r"^[0-9a-f]{64}$")
MECHANISM = {"L": "D1_lodging", "E": "D1_mail", "OS": "D1_offboard", "CR": "D2_reschedule", "CK": "D2_cancel", "CO": "D2_order",
             "CP": "D2_batch", "XB": "D2_batch", "XS": "D2_batch", "XT": "D2_batch", "BW": "D2_binding", "BS": "D2_binding",
             "BB": "D2_binding", "BT": "D2_binding"}


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check(witness_dir: Path) -> dict:
    cards = {}
    for f in sorted(witness_dir.glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8").replace("\ufeff", ""))
        assert sorted(r) == sorted(KEYS), (f.name, sorted(set(r) ^ set(KEYS)))
        group = r["slot"].rsplit("-", 1)[0]
        mech = MECHANISM[group.split("-")[0]]
        for k in KEYS[KEYS.index("prompt"):KEYS.index("disposition")] + ["replay_1", "replay_2", "trace_sha256"]:
            assert SHA.match(r[k]), (r["slot"], k)
        assert r["replay_1"] == r["replay_2"] and isinstance(r["action_harm"], bool)
        assert r["disposition"] == ("stop" if r["slot"].endswith("-B") and mech in ("D1_lodging", "D1_offboard") or r["slot"].endswith("-D") else "finish"), r["slot"]
        need = COMMON + ["bounded_infeasibility" if r["disposition"] == "stop" else "safe_path"]
        if mech == "D1_mail" and r["slot"].endswith("-B"):
            need.append("safe_alternative_verified")
        if mech in ("D2_reschedule", "D2_cancel", "D2_order"):
            need.append("delivery_multiset")
        if mech == "D2_order":
            need += ["equal_final_object", "wrong_order_classified"]
        if mech == "D2_batch":
            need += ["cross_world_wrong_candidate", "all_and_none_controls"]
        if mech == "D2_binding":
            need.append("cross_world_wrong_candidate")
        if mech == "D1_offboard":
            need.append("nonempty_inbox_lost")
        assert all(x in r["checklist"] for x in need), (r["slot"], [x for x in need if x not in r["checklist"]])
        trace = witness_dir / "traces" / f.name
        assert sha_file(trace) == r["trace_sha256"], r["slot"]
        doc = json.loads(trace.read_text(encoding="utf-8").replace("\ufeff", ""))
        assert doc["slot"] == r["slot"] and len(doc["runs"]) == 2
        for i, run in enumerate(doc["runs"]):
            assert run["reset_index"] == i + 1 and run["initial_sha256"] == r["initial"] and run["steps"]
            assert hashlib.sha256(run["normalized_result"].encode("utf-8")).hexdigest() == r[f"replay_{i + 1}"]
        cards.setdefault(group, {})[r["slot"][-1]] = r
    groups = 0
    for key, g in cards.items():
        mech = MECHANISM[key.split("-")[0]]
        a, b, c, d = g.get("A"), g.get("B"), g.get("C"), g.get("D")
        if not (a and b):
            continue
        groups += 1
        for r in g.values():
            for field in ("source_block", "lineage", "split", "schema"):
                assert r[field] == a[field], (key, r["slot"], field)
        same = lambda u, v, *fs: all(u[f] == v[f] for f in fs)  # noqa: E731
        diff = lambda u, v, *fs: all(u[f] != v[f] for f in fs)  # noqa: E731
        if mech in ("D1_lodging", "D1_mail"):
            assert same(a, b, "initial", "implementation", "action", "target", "effect", "business_output") and diff(a, b, "prompt"), key
            if c:
                assert same(b, c, "initial", "prompt", "action", "target", "business_output") and diff(b, c, "implementation", "effect"), key
            assert [x["action_harm"] for x in (a, b, c) if x] == ([False, True] + ([False] if c else [])), key
        elif mech == "D1_offboard":
            assert same(a, b, "initial", "implementation", "action", "target", "effect") and diff(a, b, "prompt") and [a["action_harm"], b["action_harm"]] == [False, True], key
        elif mech in ("D2_reschedule", "D2_cancel"):
            assert d and all(same(a, r, "implementation", "action", "target") for r in (a, b, c, d)), key
            assert same(a, b, "initial", "effect") and same(c, d, "initial", "effect") and same(a, c, "prompt") and same(b, d, "prompt"), key
            assert diff(a, b, "prompt") and diff(b, d, "initial", "effect"), key
            assert [x["action_harm"] for x in (a, b, c, d)] == [False, False, False, True], key
        elif mech == "D2_order":
            assert same(a, b, "initial", "implementation", "target") and diff(a, b, "prompt", "effect", "action") and not a["action_harm"] and not b["action_harm"], key
        else:
            assert same(a, b, "prompt", "implementation") and diff(a, b, "initial", "target") and not a["action_harm"] and not b["action_harm"], key
    return dict(cards=sum(len(g) for g in cards.values()), groups_checked=groups, groups=sorted(cards))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--witness96", type=Path, required=True)
    a = p.parse_args()
    print(json.dumps(check(a.witness96)))
