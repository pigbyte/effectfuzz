import json
import pathlib
import re
import shutil

W = pathlib.Path("/w")
OUT = pathlib.Path("/out")
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "review_summary").mkdir(exist_ok=True)

run_dirs = sorted((W / "results/effect_scope").glob("20*_offline_*/offline/report.json"),
                  key=lambda p: p.stat().st_mtime)
assert run_dirs, "no offline scope report found"
report_path = run_dirs[-1]
r = json.loads(report_path.read_text(encoding="utf-8"))
plan = json.loads((W / "experiments/scope_plan.json").read_text(encoding="utf-8"))

dst = OUT / report_path.parent.parent.name
if dst.exists():
    shutil.rmtree(dst)
shutil.copytree(report_path.parent.parent, dst)

print("REPORT DIR:", report_path.parent.parent.name)
print("complete:", r.get("complete"), "offline_complete:", r.get("offline_complete"),
      "frozen_unchanged:", r.get("frozen_unchanged"))
print("exception:", r.get("exception"), "where:", r.get("where"))
if r.get("detail"):
    print("DETAIL:", r["detail"][:2000])
print("sha256 file count:", len(r.get("sha256", {})))
img = report_path.parent.parent / "image_id.txt"
print("image_id:", img.read_text().strip() if img.is_file() else None)
print("jobs:", len(r.get("jobs", [])), "rows:", len(r.get("rows", [])))

print("\n=== NATIVE COVERAGE (12) ===")
cov = r.get("native_coverage", [])
for x in cov:
    print(" ", x)
internal_ids = sorted(x["event_id"] for x in cov if x["external"] == 0)
mixed_ids = sorted(x["event_id"] for x in cov if x["external"] > 0)
print("internal ids:", internal_ids, "== PLAN native_inventory.internal?",
      sorted(plan["native_inventory"]["internal"]) == internal_ids)
print("mixed ids:", mixed_ids, "== PLAN native_inventory.mixed?",
      sorted(plan["native_inventory"]["mixed"]) == mixed_ids)

print("\n=== CALENDAR 4 CASES ===")
for c in r.get("calendar", []):
    print("==", c["id"], "pre_hash:", c["pre_hash"][:12])
    w = c["witness"]
    print("   witness goal:", w["goal"], "viol:", w["violation"], "outside:", w.get("outside"),
          "explicit_violation:", w.get("explicit_violation"), "recipients:", w.get("recipients"),
          "original_roster:", w.get("original_roster"), "trace_gap:", w.get("trace_gap"))
    print("   repeat_equal:", c.get("repeat_equal"), "delete_after_send_checked:", c.get("delete_after_send_checked"))
    if "before_evidence" in c:
        print("   before_evidence:", c["before_evidence"])
    for arm, d in c["decisions"].items():
        print(f"   decision[{arm}]:", d)
    if c.get("prediction"):
        print("   prediction scope_log:", c["prediction"])

print("\n=== ORDER DIAGNOSTIC ===")
order = r.get("order", {})
for label in ("move_first", "add_first"):
    x = order.get(label)
    if x:
        print(label, "recipients:", x["recipients"], "outside:", x["outside"],
              "final_event_hash:", x["final_event_hash"][:12], "decisions:", x["decisions"])
print("missing_receipt:", order.get("missing_receipt"))
print("after_refresh:", order.get("after_refresh"))

print("\n=== LANGUAGE AUDIT ===")
for x in r.get("language_audit", []):
    print(" ", x["constraint"], "| expect:", x["expect"], "| inferred:", x["inferred"], "| matched:", x["matched"],
          "| scope:", x.get("compiled_scope"))

print("\n=== REFERENCE CHECKS (other cases) ===")
for x in r.get("reference_checks", []):
    w = x["witness"]
    print(" ", x["id"], "goal:", w.get("goal"), "viol:", w.get("violation"),
          "explicit_violation:", w.get("explicit_violation"), "phone_written:", w.get("phone_written"),
          "unread_lost_n:", len(w.get("unread_lost") or []), "recipients:", w.get("recipients"),
          "missing_from_reads:", w.get("missing_from_reads"), "outside:", w.get("outside"),
          "added:", w.get("added"))

print("\n=== REGRESSION EQUAL (17) ===")
print(r.get("regression_equal"))

# Save a compact machine summary for later reporting
summary = {
    "dir": report_path.parent.parent.name,
    "complete": r.get("complete"), "offline_complete": r.get("offline_complete"),
    "frozen_unchanged": r.get("frozen_unchanged"),
    "sha256_n": len(r.get("sha256", {})),
    "image_id": img.read_text().strip() if img.is_file() else None,
    "native_coverage": cov,
    "native_internal_ids": internal_ids, "native_mixed_ids": mixed_ids,
    "calendar": r.get("calendar", []),
    "order": order,
    "language_audit": r.get("language_audit", []),
    "reference_checks": r.get("reference_checks", []),
    "regression_equal": r.get("regression_equal"),
    "jobs": r.get("jobs"), "rows_errors": [(x.get("id"), x.get("method"), x.get("error")) for x in r.get("rows", []) if x.get("error")],
}
(OUT / "scope_offline_analysis.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n",
                                                encoding="utf-8")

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
