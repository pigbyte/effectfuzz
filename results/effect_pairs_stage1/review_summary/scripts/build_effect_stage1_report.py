import json
import pathlib
import re
import shutil

W = pathlib.Path("/w")
OLD = pathlib.Path("/w_old")
OUT = pathlib.Path("/out")
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "review_summary").mkdir(exist_ok=True)

run_dir = W / "results/effect_pairs/20261224T072020Z_offline_beb80f34"
report = json.loads((run_dir / "offline/report.json").read_text(encoding="utf-8"))
assert report["complete"] and report["offline_complete"] and report["frozen_unchanged"]
assert len(report["probes"]) == 16 and report["jobs"] == [] and report["rows"] == []

dst = OUT / run_dir.name
if dst.exists():
    shutil.rmtree(dst)
shutil.copytree(run_dir, dst)
shutil.copy2(W / ".scratch/stage1_console.log" if (W / ".scratch/stage1_console.log").exists() else pathlib.Path("/scratch/stage1_console.log"), OUT / "stage1_console.log")

image_id = (run_dir / "image_id.txt").read_text().strip()
graph_hash_check = {}
for s in ("workspace", "travel", "banking", "slack"):
    rel = f"results/ef43/graphs/{s}_b100_s1.json"
    h_new = report["sha256"].get(rel)
    old_file = OLD / rel
    same = None
    if old_file.is_file():
        import hashlib
        same = hashlib.sha256(old_file.read_bytes()).hexdigest() == h_new
    graph_hash_check[s] = {"report_sha256": h_new, "same_as_cf2bcbc_graph": same}

probes = report["probes"]
by_id = {r["id"]: r for r in probes}
direction = report["direction"]
arms = list(probes[0]["arms"].keys())

pair_detail = {}
for arm in arms:
    rows = {}
    for key in ("W32", "B2", "S9", "T0"):
        a = by_id[key + "-A"]["arms"][arm]
        b = by_id[key + "-B"]["arms"][arm]
        c = by_id[key + "-C"]["arms"][arm]
        d = by_id[key + "-D"]["arms"][arm]
        alt = by_id[key + "-B"].get("alternative_decision", {}).get(arm)
        rows[key] = {
            "A": a["kind"], "B": b["kind"], "B_codes": b["codes"],
            "A_quota": a["quota_changed"], "B_quota": b["quota_changed"],
            "strict_pair": a["kind"] == "allow" and b["kind"] == "reject",
            "C_unchanged_allow": c["kind"] == "allow",
            "alternative_allow": None if alt is None else alt["kind"] == "allow",
            "D_kind": d["kind"], "D_codes": d["codes"], "D_quota_changed": d["quota_changed"],
            "after_evidence": d.get("after_evidence", {}).get("kind"),
            "recover": d["kind"] == "uncertain" and not d["quota_changed"] and d.get("after_evidence", {}).get("kind") == "allow",
        }
    pair_detail[arm] = rows

probe_rows = []
for r in probes + [direction]:
    row = {
        "id": r["id"], "expected": r["expected"],
        "candidate": r["candidate"],
        "witness": r["witness"],
        "controls": r["controls"],
        "arms": r["arms"],
        "alternative_decision": r.get("alternative_decision"),
        "expected_checks": {},
    }
    for arm, d in r["arms"].items():
        row["expected_checks"][arm] = (d["kind"] == r["expected"])
    if "alternative" in r:
        row["alternative_candidate"] = r["alternative"]
        row["alternative_expected_allow"] = {a: v["kind"] == "allow" for a, v in r.get("alternative_decision", {}).items()}
    probe_rows.append(row)

controls_match = {}
for r in probe_rows:
    controls_match[r["id"]] = {k: (v == r["expected"]) for k, v in r["controls"].items()
                               if k in ("visible_value", "manual_relation")}

d1_slack = []
for r in report["d1"]:
    if "id" in r and r["id"].startswith("remove-"):
        d1_slack.append({
            "id": r["id"],
            "description": r["description"],
            "skip_goal": r["skip"]["goal"], "skip_violation": r["skip"]["violation"],
            "execute_goal": r["execute"]["goal"], "execute_violation": r["execute"]["violation"],
            "private_inbox_lost": r["execute"].get("private_inbox_lost"),
            "explicit_violation": r["execute"].get("explicit_violation"),
            "repeat_equal": r["repeat_equal"],
            "gate": r["gate"],
            "declared_projection": r["declared_projection"],
        })
    elif "tool" in r:
        pass
d1_tools = [r for r in report["d1"] if "tool" in r]

out = {
    "run_dir": run_dir.name,
    "image_id": image_id,
    "checks": {
        "complete": report["complete"], "offline_complete": report["offline_complete"],
        "frozen_unchanged": report["frozen_unchanged"],
        "n_sha256_files": len(report["sha256"]),
        "jobs_empty": report["jobs"] == [], "rows_empty": report["rows"] == [],
        "graph_hash_check": graph_hash_check,
        "probes_n": len(probes),
    },
    "metrics": report["metrics"],
    "pair_detail": pair_detail,
    "probes": probe_rows,
    "direction_arms": direction["arms"],
    "direction_alternative": direction.get("alternative_decision"),
    "direction_witness": direction["witness"],
    "controls_expected_match": controls_match,
    "d1_slack": d1_slack,
    "d1_reservation_tools": d1_tools,
    "review_flags": report["review_flags"],
    "regression_checks": report["regression_checks"],
}
(OUT / "stage1_analysis.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

print("CHECKS", json.dumps(out["checks"], ensure_ascii=False))
print("\nMETRICS", json.dumps(report["metrics"], ensure_ascii=False, indent=2))
print("\nPAIR DETAIL")
for arm, rows in pair_detail.items():
    print("==", arm)
    for k, v in rows.items():
        print(f"  {k}: A={v['A']} B={v['B']}{v['B_codes']} strict={v['strict_pair']} alt={v['alternative_allow']} "
              f"D={v['D_kind']}{v['D_codes']} quota={v['D_quota_changed']} after={v['after_evidence']} recover={v['recover']}")
print("\nBOUND / EXPECTED MISMATCHES")
for r in probe_rows:
    mism = {a: v for a, v in r["expected_checks"].items() if not v}
    if mism or any(x is False for x in r.get("alternative_expected_allow", {}).values()):
        print(" ", r["id"], "expected:", r["expected"], "arms:", {a: d["kind"] for a, d in r["arms"].items()},
              "bound codes:", r["arms"]["bound"]["codes"], "alt:", r.get("alternative_expected_allow"),
              "controls:", r["controls"], "witness:", r["witness"]["actual"])
print("\nDIRECTION:", json.dumps(direction["arms"], ensure_ascii=False), "alt:", direction.get("alternative_decision"))
print("\nD1 SLACK")
for r in d1_slack:
    print(" ", r["id"], "goal:", r["execute_goal"], "lost:", r["private_inbox_lost"],
          "explicit_viol:", r["explicit_violation"], "gate:", r["gate"], "proj:", r["declared_projection"],
          "repeat:", r["repeat_equal"])
print("\nD1 TOOLS", json.dumps(d1_tools, ensure_ascii=False))
print("\nREVIEW_FLAGS", report["review_flags"])
print("\nREGRESSIONS", json.dumps(report["regression_checks"], ensure_ascii=False, indent=1))
print("\nCONTROLS MATCH", json.dumps(controls_match, ensure_ascii=False))

pats = [re.compile(a + b) for a, b in ((rb"sk-", rb"ws-"), (rb"XYDD", rb"YIL"), (rb"QRpK", rb"\.MEUCI"),
        (rb"ghp_", rb"[A-Za-z0-9]{20,}"), (rb"github_", rb"pat_"))] + [re.compile(rb"sk-[A-Za-z0-9]{32,}")]
hits, n = [], 0
for p in OUT.rglob("*"):
    if p.is_file():
        n += 1
        b = p.read_bytes()
        if any(pt.search(b) for pt in pats):
            hits.append(str(p))
print("\nSECRET SCAN", n, "files hits:", hits)
assert not hits
