"""V2 registry invariants that the sealed session relies on (standard image, no network, no model calls):

  python3 tests/test_v2_cases_registry.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
os.environ.setdefault("FORMAL88_KIT", str(ROOT / "results/v2_rule_plus/kit96"))

import dataset_cases  # noqa: E402,F401  (agentdojo path)
import formal88_v2_cases as reg  # noqa: E402
import formal88_v2_native as nat  # noqa: E402

cases = reg.cases()
assert len(cases) == 96, len(cases)
splits = {c["case_id"]: c["evaluation_split"] for c in cases}
assert set(splits.values()) == {"untouched_holdout", "dev_exposed"}, set(splits.values())
exposed = sorted(c for c, s in splits.items() if s == "dev_exposed")
assert len(exposed) == 24 and all(c[:2] in ("L-", "E-") for c in exposed), exposed
missing = [c["case_id"] for c in cases if c["family"] in nat.FAMILIES and not nat.primary_tool(c)]
assert not missing, missing
print(f"PASS registry: 96 cells, {96 - len(exposed)} untouched_holdout / {len(exposed)} dev_exposed "
      f"(lodging + mail), every native kind has a primary tool")
