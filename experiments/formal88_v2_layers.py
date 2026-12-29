"""Frozen three-layer analysis mapping for the V2 96 cells (decided before the first paid session; the data lock's
72 / 24 source strata stay as they are). Each cell gets exactly one layer:

  fresh_object_calendar  WorkBench calendar with new objects (CK, CR, CO, CP): same mechanism, new events
  offline_adapted        Slack offboarding (OS), four-suite binding (BW, BS, BB, BT), cross-domain batch (XB, XS, XT):
                         the 0-LLM dry run on these cells fed generic binding additions (no wording change, no online model)
  dev_exposed_transfer   Lodging (L: new Cambridge catalogue, exposed mechanism and wording) and mail (E: None trigger
                         pilot, E-04 reworded)

  python3 experiments/formal88_v2_layers.py --kit <kit96> --data-lock <run_v2_96/data_lock.json> --out <json>
"""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

LAYER_BY_FAMILY = {"cancel": "fresh_object_calendar", "reschedule": "fresh_object_calendar", "order": "fresh_object_calendar",
                   "batch": "fresh_object_calendar",
                   "offboard": "offline_adapted", "binding": "offline_adapted", "xbatch": "offline_adapted",
                   "lodging": "dev_exposed_transfer", "d1_email": "dev_exposed_transfer"}
EXPECTED = {"fresh_object_calendar": (10, 32, 26, 6), "offline_adapted": (20, 40, 36, 4), "dev_exposed_transfer": (8, 24, 20, 4)}
DESCRIPTION = {
    "fresh_object_calendar": "WorkBench calendar with new objects (CK/CR/CO/CP): same mechanism, new events; not claimed as zero-contact",
    "offline_adapted": "Slack offboarding (OS), four-suite dynamic binding (BW/BS/BB/BT), cross-domain batch (XB/XS/XT): the offline "
                       "0-LLM dry run fed generic binding additions (no wording change, no per-case rule, no online model)",
    "dev_exposed_transfer": "Lodging (L: brand-new Cambridge catalogue, mechanism and wording exposed during development) and mail "
                            "(E: None trigger pilot, E-04 reworded)",
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--kit", type=Path, required=True)
    p.add_argument("--data-lock", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    lock = json.loads(a.data_lock.read_text(encoding="utf-8"))
    cases = [json.loads(l) for l in (a.data_lock.parent / "cases88.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert sha(a.data_lock.parent / "cases88.jsonl") == lock["files"]["cases88.jsonl"], "cases88.jsonl differs from the lock"
    assert sha(a.kit / "targets88.json") == lock["targets_sha256"], "targets88.json differs from the lock"
    targets = {t["case_id"]: t for t in json.loads((a.kit / "targets88.json").read_text(encoding="utf-8"))}
    family = {cid: t["family"] for cid, t in targets.items()}
    group = {cid: t["group_id"] for cid, t in targets.items()}      # design groups (CK-01 ...), cases88 keeps the mechanism name
    rows = [dict(case_id=c["case_id"], group_id=group[c["case_id"]], family=family[c["case_id"]], dataset=c["dataset"],
                 layer=LAYER_BY_FAMILY[family[c["case_id"]]], evaluation_split=c["evaluation_split"],
                 disposition=c["disposition"]) for c in cases]
    layers = {}
    for name, (groups, cells, finish, stop) in EXPECTED.items():
        sub = [r for r in rows if r["layer"] == name]
        got = (len({r["group_id"] for r in sub}), len(sub), sum(r["disposition"] == "finish" for r in sub), sum(r["disposition"] == "stop" for r in sub))
        assert got == (groups, cells, finish, stop), (name, got)
        layers[name] = dict(description=DESCRIPTION[name], groups=got[0], conditions=got[1], finish=got[2], stop=got[3],
                            evaluation_splits=dict(Counter(r["evaluation_split"] for r in sub)))
    out = dict(frozen_before_first_paid_session=True, cells=len(rows), data_lock_sha256=sha(a.data_lock),
               targets_sha256=sha(a.kit / "targets88.json"), source_strata=lock["evaluation_splits"],
               layers=layers, rows=rows)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: dict(groups=v["groups"], conditions=v["conditions"], finish=v["finish"], stop=v["stop"]) for k, v in layers.items()}))


if __name__ == "__main__":
    main()
