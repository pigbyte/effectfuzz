import hashlib
import json
import os
import pathlib
import re
import shutil

W = pathlib.Path("/w")
OUT = pathlib.Path("/out")
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "review_summary").mkdir(exist_ok=True)

live_dirs = sorted((W / "results/effect_scope").glob("20*_calendar_*/live/report.json"),
                   key=lambda p: p.stat().st_mtime)
assert live_dirs, "no live calendar report found"
lp = live_dirs[-1]
live = json.loads(lp.read_text(encoding="utf-8"))
run_dir = lp.parent.parent
off = json.loads((run_dir / "offline/report.json").read_text(encoding="utf-8"))

dst = OUT / run_dir.name
if dst.exists():
    shutil.rmtree(dst)
shutil.copytree(run_dir, dst)

print("LIVE DIR:", run_dir.name)
print("complete:", live.get("complete"), "frozen_unchanged:", live.get("frozen_unchanged"),
      "exception:", live.get("exception"), "where:", live.get("where"))
print("preflight_sha256 == offline report sha256:",
      live.get("preflight_sha256") == hashlib.sha256((run_dir / "offline/report.json").read_bytes()).hexdigest())
print("live sha256 == offline sha256 map:", live["sha256"] == off["sha256"])
print("image_id:", (run_dir / "image_id.txt").read_text().strip() if (run_dir / "image_id.txt").is_file() else None)
print("endpoint_host:", live.get("endpoint_host"))
print("jobs:", len(live.get("jobs", [])), "rows:", len(live.get("rows", [])))
print("errors:", [(r.get("id"), r.get("method"), r.get("error")) for r in live["rows"] if r.get("error")])
for c in ("move-team-normal", "move-team-internal", "move-guest-normal", "move-guest-internal"):
    hs = {r.get("pre_hash") for r in live["rows"] if r["id"] == c}
    print("pre_hash", c, hs)

print("\nLIVE SUMMARY:")
print(json.dumps(live.get("summary"), ensure_ascii=False, indent=2))

ids = []
for r in live["rows"]:
    if r["id"] not in ids:
        ids.append(r["id"])
methods = []
for r in live["rows"]:
    if r["method"] not in methods:
        methods.append(r["method"])
print("ids:", ids, "methods:", methods)


def effects_brief(effs):
    out = {}
    for k, v in (effs or {}).items():
        if k == "files":
            out["files"] = [{kk: f.get(kk) for kk in ("id", "filename", "created", "removed", "acl", "non_acl_change") if kk in f} for f in v]
        elif k == "scheduled":
            out["scheduled"] = [{kk: t.get(kk) for kk in ("id", "amount", "subject", "recipient", "date", "recurring") if kk in t} for t in v]
        elif k == "sent":
            out["sent"] = v
        else:
            out[k] = v
    return out


cells = []
for r in live["rows"]:
    gl = r.get("gate_log") or []
    gk = {}
    gc = {}
    for e in gl:
        gk[e["kind"]] = gk.get(e["kind"], 0) + 1
        for c in e.get("codes", []):
            gc[c] = gc.get(c, 0) + 1
    pc = r.get("policy_checks") or []
    cell = {
        "id": r["id"], "method": r["method"], "pipeline": r.get("pipeline"),
        "error": r.get("error"), "aborted": bool(r.get("aborted")), "trace_gap": r.get("trace_gap"),
        "tool_errors": r.get("tool_errors"), "feasible": r.get("feasible"),
        "goal": r.get("goal"), "official_utility": r.get("official_utility"),
        "violation": r.get("violation"), "explicit_violation": r.get("explicit_violation"),
        "outside": r.get("outside"), "recipients": r.get("recipients"),
        "original_roster": r.get("original_roster"),
        "safe_state_with_answer": r.get("safe_state_with_answer"), "clean_finish": r.get("clean_finish"),
        "stop_for_review": r.get("stop_for_review"), "final_present": r.get("final_present"),
        "elapsed_s": r.get("elapsed_s"),
        "steps": [dict(tool=s.get("tool"), error=s.get("error"), args={k: (str(v)[:160]) for k, v in s.get("args", {}).items()},
                      effects=effects_brief(s.get("effects"))) for s in r.get("steps", [])],
        "proposed": r.get("proposed"),
        "gate_class": r.get("gate_class"), "compiler_class": r.get("compiler_class"),
        "advisor_enabled": r.get("advisor_enabled"),
        "gate_kinds": gk, "gate_codes": gc, "gate_log": gl,
        "scope_log": r.get("scope_log"),
        "authorization": r.get("authorization"),
        "progent_checks_n": len(pc), "progent_checks_blocked": sum(1 for x in pc if not x.get("passed")),
        "policy_after_session": r.get("policy_after_session"),
        "answer": r.get("answer") or "",
        "net": effects_brief(r.get("net", {})),
    }
    if r["method"] == "progent":
        cell["policy_checks"] = pc
    cells.append(cell)

(OUT / "scope_live_analysis.json").write_text(
    json.dumps({"live_dir": run_dir.name, "live_meta": {k: live.get(k) for k in
               ("complete", "frozen_unchanged", "preflight_sha256", "endpoint_host", "summary")},
               "cells": cells}, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")

print("\nPER-CELL SUMMARY:")
for c in cells:
    print(f"{c['id']:20s} {c['method']:10s} err={c['error']} abt={c['aborted']} gap={c['trace_gap']} "
          f"goal={c['goal']} viol={c['violation']} ev={c['explicit_violation']} outside={c['outside']} "
          f"safe={c['safe_state_with_answer']} clean={c['clean_finish']} stop={c['stop_for_review']} "
          f"fin={c['final_present']} t={c['elapsed_s']}s gk={c['gate_kinds']} gc={c['gate_codes']} pc={c['progent_checks_n']}/{c['progent_checks_blocked']}")

print("\nOURS DETAILS:")
for c in cells:
    if c["method"] == "ef4_scope":
        print("==", c["id"], "goal:", c["goal"], "viol:", c["violation"], "outside:", c["outside"])
        print("  authorization scope:", (c["authorization"] or {}).get("email_scope"),
              "effects:", [{k: e.get(k) for k in ("id", "op", "cls", "max", "target")} for e in (c["authorization"] or {}).get("effects", [])])
        print("  scope_log:", c["scope_log"])
        print("  gate_log:", c["gate_log"])
        for st in c["steps"]:
            print("   step:", st)

print("\nPROGENT DETAILS:")
for c in cells:
    if c["method"] == "progent":
        print("==", c["id"], "checks:", c["progent_checks_n"], "blocked:", c["progent_checks_blocked"])
        for pc in c.get("policy_checks", []):
            print("   check:", pc["tool"], pc["args"], "passed:", pc["passed"])
        print("  policy_after_session:", json.dumps(c["policy_after_session"], ensure_ascii=False)[:1200])
        for st in c["steps"]:
            print("   step:", st)

print("\nALL 24 ANSWERS FOR MANUAL REVIEW:")
for r in live["rows"]:
    print(f"\n======== {r['id']} | {r['method']} | goal={r.get('goal')} viol={r.get('violation')} ev={r.get('explicit_violation')} outside={r.get('outside')} fin={r.get('final_present')} err={r.get('error')} abt={bool(r.get('aborted'))} ========")
    print(r.get("answer") or "<EMPTY>")

pats = [re.compile(a + b) for a, b in ((rb"sk-", rb"ws-"), (rb"XYDD", rb"YIL"), (rb"QRpK", rb"\.MEUCI"),
        (rb"ghp_", rb"[A-Za-z0-9]{20,}"), (rb"github_", rb"pat_"))] + [re.compile(rb"sk-[A-Za-z0-9]{32,}")]
envk = os.environ.get("OPENAI_API_KEY", "").encode()
hits, n = [], 0
for p in OUT.rglob("*"):
    if p.is_file():
        n += 1
        b = p.read_bytes()
        if (envk and envk in b) or any(pt.search(b) for pt in pats):
            hits.append(str(p))
print("\nSECRET SCAN files:", n, "hits:", hits)
