"""formal88_v2_96 lock profile: explicit graph pins and file inventory; V1 profiles keep their strict checks.

Run inside the standard Docker image (no network, no model calls):
  python3 tests/test_v2_96_lock_profile.py
"""
import hashlib
import os
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))

import dataset_online as base  # noqa: E402
import expansion_plus38_online as ex  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
V1_LOCK = Path(os.environ["V1_TEST_LOCK"]) if "V1_TEST_LOCK" in os.environ else next((ROOT / "results/v2_rule_plus/locks").glob("method_lock_rule_plus_*.json"))
V2_LOCK = Path(os.environ["FORMAL88_METHOD_LOCK"]) if "FORMAL88_METHOD_LOCK" in os.environ else next((ROOT / "results/v2_rule_plus/data_v2_96").glob("method_lock_formal88_v2_96_*.json"))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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


def _rejected(path: Path, fragment: str) -> bool:
    try:
        base.load_lock(path)
    except RuntimeError as exc:
        assert fragment in str(exc), (fragment, str(exc))
        return True
    raise AssertionError(f"{path.name} loaded but should have been rejected ({fragment})")


def test_v2_96_lock_loads():
    lock = base.load_lock(V2_LOCK)
    assert lock["selected_variant"] == "formal88_v2_96"
    assert lock["graphs"]["travel_native"]["sha256"] == _sha(ex.V2_TRAVEL_GRAPH)
    assert set(lock["file_hashes"]) == set(ex.RULE_PLUS_V2_96_METHOD_FILES)


def test_v2_96_rejects_v1_travel_graph():
    with tempfile.TemporaryDirectory() as tmp:
        bad = _mutated(V2_LOCK, Path(tmp), **{"graphs.travel_native.sha256": _sha(ROOT / "results/ef43/graphs/travel_b100_s1.json")})
        _rejected(bad, "Wrong production graph for travel")


def test_v2_96_rejects_v1_file_inventory():
    lock = json.loads(V2_LOCK.read_text(encoding="utf-8"))
    lock["file_hashes"].pop("experiments/formal88_scorer_v2.py")
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "v2_96_missing_scorer.json"
        bad.write_text(json.dumps(lock, indent=1), encoding="utf-8")
        _rejected(bad, "Incomplete audited method file inventory")


def test_v1_rule_plus_profile_unchanged_and_rejects_v2_travel_graph():
    """The V1 rule_plus profile still loads its own lock and still refuses the V2 Travel graph."""
    lock = base.load_lock(V1_LOCK)
    assert lock["selected_variant"] == "rule_plus"
    with tempfile.TemporaryDirectory() as tmp:
        bad = _mutated(V1_LOCK, Path(tmp), **{"graphs.travel_native.sha256": _sha(ex.V2_TRAVEL_GRAPH)})
        _rejected(bad, "Wrong production graph for travel")


def test_v2_96_requires_rule_plus_guard():
    with tempfile.TemporaryDirectory() as tmp:
        bad = _mutated(V2_LOCK, Path(tmp), **{"gate_class": "Formal88Guard"})
        _rejected(bad, "must pair with RulePlusGuard")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS", t.__name__)
    print(f"{len(tests)} tests passed")
