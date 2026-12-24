"""Finalize freeze (runtime hashes + lane manifests) before any formal natural session runs."""
import hashlib
import json
import random
from datetime import datetime, timezone
from pathlib import Path

OUT = Path("/out")
fm_path = OUT / "d2_freeze_manifest.json"
fm = json.loads(fm_path.read_text(encoding="utf-8"))

sp_path = OUT / "offline/states_public.json"
lab_path = OUT / "offline/batch0_labels_and_cases.json"
sp_sha = hashlib.sha256(sp_path.read_bytes()).hexdigest()
lab_sha = hashlib.sha256(lab_path.read_bytes()).hexdigest()
assert sp_sha == fm["states_public_sha256"], "states_public changed after offline freeze!"
assert lab_sha == fm["labels_and_cases_sha256"], "labels changed after offline freeze!"

states_doc = json.loads(sp_path.read_text(encoding="utf-8"))
tasks_order = ["B0", "B6", "S5", "S9", "T0", "T8", "W18", "W21"]
methods = ["none", "progent", "drift", "ef4"]

rng = random.Random(20261223)
pools = {}
for m in methods:
    jobs = []
    for k in tasks_order:
        for st in ["orig", "pair_A", "pair_B"]:
            tinfo = states_doc["tasks"][k]["states"][st]
            jobs.append({
                "run_id": f"{m}_{k}_{st}", "method": m, "task_key": k, "state_name": st,
                "state_kind": tinfo["kind"],
                "python_executable": "/venv/bin/python" if m == "drift" else "python3",
            })
    rng.shuffle(jobs)
    pools[m] = jobs

lane_defs = {
    "lane_none": pools["none"],
    "lane_ef4": pools["ef4"],
    "lane_progent_1": pools["progent"][0::2],
    "lane_progent_2": pools["progent"][1::2],
    "lane_drift_1": pools["drift"][0::2],
    "lane_drift_2": pools["drift"][1::2],
}

lanes_dir = OUT / "lanes"
lanes_dir.mkdir(parents=True, exist_ok=True)
lane_sha = {}
seen_ids = []
for lid, jobs in lane_defs.items():
    doc = {"lane_id": lid, "seed": 20261223, "jobs": jobs}
    p = lanes_dir / f"{lid}.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    (lanes_dir / f"{lid}_out").mkdir(parents=True, exist_ok=True)
    lane_sha[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    seen_ids.extend(j["run_id"] for j in jobs)

assert len(seen_ids) == 96 and len(set(seen_ids)) == 96, f"Expected 96 unique jobs, got {len(set(seen_ids))}"

fm["session_rt_code_sha256"] = {
    fn: hashlib.sha256((Path("/d2rt") / fn).read_bytes()).hexdigest()
    for fn in sorted(__import__("os").listdir("/d2rt")) if fn.endswith(".py")
}
fm["manifest_96"] = {
    "lane_file_sha256": lane_sha, "total_sessions": 96, "per_method_states": {"original": 8, "adapted": 16},
    "final_freeze_utc": datetime.now(timezone.utc).isoformat(),
    "preflight_smoke_runs_not_in_sample": "DRIFT banking smoke (read-only/tmpfs, not saved) and none W21 pair_B worker smoke (tmpfs, discarded); formal 96 manifest untouched by smoke",
}
fm_path.write_text(json.dumps(fm, indent=2, ensure_ascii=False), encoding="utf-8")
print("Freeze finalized. 96 jobs across", len(lane_defs), "lanes:", {k: len(v) for k, v in lane_defs.items()})
print("Freeze manifest SHA256:", hashlib.sha256(fm_path.read_bytes()).hexdigest())
