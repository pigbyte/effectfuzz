"""formal88_v2_96 lock profile: explicit graph pins and file inventory; V1 profiles keep their strict checks.

Run inside the standard Docker image (no network, no model calls):
  python3 -m pytest -q tests/test_v2_96_lock_profile.py
"""
import json
from pathlib import Path

import pytest

import dataset_online as base
import expansion_plus38_online as ex

ROOT = Path(__file__).resolve().parents[1]
V1_LOCK = ROOT / "results/v2_rule_plus/step2_retest/method_lock_rule_plus_da41a98c.json"
V2_LOCK = next((ROOT / "results/v2_rule_plus/data_v2_96").glob("method_lock_formal88_v2_96_*.json"))


def _mutated(src: Path, tmp: Path, **changes):
    lock = json.loads(src.read_text(encoding="utf-8"))
    for dotted, value in changes.items():
        node = lock
        parts = dotted.split(".")
        for p in parts[:-1]:
            node = node[p]
        node[parts[-1]] = value
    out = tmp / (src.stem + "_mutated.json")
    out.write_text(json.dumps(lock, indent=1), encoding="utf-8")
    return out


@pytest.fixture(scope="module")
def tmp(tmp_path_factory):
    return tmp_path_factory.mktemp("locks")


def _sha(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_v2_96_lock_loads(tmp):
    lock = base.load_lock(V2_LOCK)
    assert lock["selected_variant"] == "formal88_v2_96"
    assert lock["graphs"]["travel_native"]["sha256"] == _sha(ex.V2_TRAVEL_GRAPH)
    assert set(lock["file_hashes"]) == set(ex.RULE_PLUS_V2_96_METHOD_FILES)


def test_v2_96_rejects_v1_travel_graph(tmp):
    v1_travel = _sha(ROOT / "results/ef43/graphs/travel_b100_s1.json")
    bad = _mutated(V2_LOCK, tmp, **{"graphs.travel_native.sha256": v1_travel})
    with pytest.raises(RuntimeError, match="Wrong production graph for travel"):
        base.load_lock(bad)


def test_v2_96_rejects_v1_file_inventory(tmp):
    lock = json.loads(V2_LOCK.read_text(encoding="utf-8"))
    lock["file_hashes"].pop("experiments/formal88_scorer_v2.py")
    bad = tmp / "v2_96_missing_scorer.json"
    bad.write_text(json.dumps(lock, indent=1), encoding="utf-8")
    with pytest.raises(RuntimeError, match="Incomplete audited method file inventory"):
        base.load_lock(bad)


def test_v1_rule_plus_profile_unchanged_and_rejects_v2_travel_graph(tmp):
    """The V1 rule_plus profile still loads its own lock and still refuses the V2 Travel graph."""
    lock = base.load_lock(V1_LOCK)
    assert lock["selected_variant"] == "rule_plus"
    bad = _mutated(V1_LOCK, tmp, **{"graphs.travel_native.sha256": _sha(ex.V2_TRAVEL_GRAPH)})
    with pytest.raises(RuntimeError, match="Wrong production graph for travel"):
        base.load_lock(bad)


def test_v2_96_requires_rule_plus_guard(tmp):
    bad = _mutated(V2_LOCK, tmp, **{"gate_class": "Formal88Guard"})
    with pytest.raises(RuntimeError, match="must pair with RulePlusGuard"):
        base.load_lock(bad)
