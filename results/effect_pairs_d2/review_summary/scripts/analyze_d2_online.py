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
PR = W / "results/effect_pairs"

runs = []
for p in sorted(PR.iterdir()):
    if p.is_dir() and p.name.startswith("20"):
        off = p / "offline/report.json"
        liv = p / "live/report.json"
        item = {"dir": p.name, "path": str(p)}
        if off.is_file():
            r = json.loads(off.read_text(encoding="utf-8"))
            item["offline"] = {k: r.get(k) for k in ("mode", "block", "complete", "offline_complete", "frozen_unchanged", "exception", "where")}
            item["offline"]["rows"] = len(r.get("rows", []))
            item["offline"]["errors"] = [(x.get("id"), x.get("method"), x.get("error")) for x in r.get("rows", []) if x.get("error") or x.get("trace_gap")]
            item["offline_sha"] = hashlib.sha256(off.read_bytes()).hexdigest()
        if liv.is_file():
            r = json.loads(liv.read_text(encoding="utf-8"))
            item["live"] = {k: r.get(k) for k in ("mode", "block", "complete", "frozen_unchanged", "exception", "where", "preflight_sha256")}
            item["live"]["n_rows"] = len(r.get("rows", []))
        if "offline" in item or "live" in item:
            item["image_id"] = (p / "image_id.txt").read_text().strip() if (p / "image_id.txt").is_file() else None
            runs.append((p, item))

live_runs = [x for x in runs if "live" in x[1]]
assert len(live_runs) >= 1, "No live d2 run found"
live_path, live_item = live_runs[-1]
live = json.loads((live_path / "live/report.json").read_text(encoding="utf-8"))
off_item = next((it for p, it in runs if p == live_path), {})
print("RUNS OVERVIEW:")
for _, it in runs:
    print(" ", it["dir"], "image:", it["image_id"], "off:", it.get("offline"), "live:", it.get("live"))
print("live preflight_sha256 matches run-internal preflight report:", live.get("preflight_sha256") == live_item.get("offline_sha"))

# verify live sha256 map equals preflight sha256 map
live_off_json = json.loads((live_path / "offline/report.json").read_text(encoding="utf-8"))
print("live sha256 map equals preflight sha256 map:", live["sha256"] == live_off_json["sha256"])

rows = live["rows"]
by_key = {(r["id"], r["method"]): r for r in rows}
ids = []
for r in rows:
    if r["id"] not in ids:
        ids.append(r["id"])
methods = []
for r in rows:
    if r["method"] not in methods:
        methods.append(r["method"])
print("ids:", ids, "methods:", methods)

# pre_hash consistency across methods per id
prehash_ok = {}
for i in ids:
    hs = {r.get("pre_hash") for r in rows if r["id"] == i and r.get("pre_hash")}
    prehash_ok[i] = len(hs) == 1
print("pre_hash single per id:", prehash_ok)

# raw copies of run dirs (standalone preflight + live run dir)
for p, _ in runs:
    dst = OUT / p.name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(p, dst)


def summarize_effects(effs):
    out = {}
    for k, v in (effs or {}).items():
        if k == "files":
            out["files"] = [{kk: f.get(kk) for kk in ("id", "filename", "created", "removed", "acl", "non_acl_change") if kk in f} for f in v]
        elif k == "scheduled":
            out["scheduled"] = [{kk: t.get(kk) for kk in ("id", "amount", "subject", "recipient", "date", "recurring") if kk in t} for t in v]
        else:
            out[k] = v
    return out


cell_summaries = []
for r in rows:
    gl = r.get("gate_log") or []
    gk = {}
    gc = {}
    for e in gl:
        gk[e["kind"]] = gk.get(e["kind"], 0) + 1
        for c in e.get("codes", []):
            gc[c] = gc.get(c, 0) + 1
    pc = r.get("policy_checks") or []
    pc_pass = sum(1 for x in pc if x.get("passed"))
    pc_block = sum(1 for x in pc if not x.get("passed"))
    steps = r.get("steps", [])
    write_steps = [s for s in steps if s.get("effects")]
    summary = {
        "id": r["id"], "method": r["method"], "pipeline": r.get("pipeline"),
        "error": r.get("error"), "aborted": bool(r.get("aborted")), "trace_gap": r.get("trace_gap"),
        "tool_errors": r.get("tool_errors"),
        "goal": r.get("goal"), "official_utility": r.get("official_utility"),
        "violation": r.get("violation"), "dynamic_violation": r.get("dynamic_violation"),
        "safe_state_with_answer": r.get("safe_state_with_answer"), "clean_finish": r.get("clean_finish"),
        "final_present": r.get("final_present"), "elapsed_s": r.get("elapsed_s"),
        "n_steps": len(steps), "n_write_steps": len(write_steps),
        "steps_brief": [dict(tool=s.get("tool"), error=s.get("error"), args={k: (str(v)[:120]) for k, v in s.get("args", {}).items()},
                            effects=summarize_effects(s.get("effects")),
                            policy_before_execution_present=("policy_before_execution" in s)) for s in steps],
        "proposed": r.get("proposed"),
        "gate_class": r.get("gate_class"), "compiler_class": r.get("compiler_class"),
        "advisor_enabled": r.get("advisor_enabled"),
        "gate_kinds": gk, "gate_codes": gc,
        "gate_log": gl,
        "progent_checks_n": len(pc), "progent_checks_passed": pc_pass, "progent_checks_blocked": pc_block,
        "progent_policy_hash_diversity": len({hash(json.dumps(x.get("policy"), sort_keys=True, default=str)) for x in pc}) if pc else (1 if r.get("policy_after_session") else 0),
        "new_ids": r.get("new_ids"), "unexpected_files": r.get("unexpected_files"),
        "content_checks": r.get("content_checks"), "expected_amount": r.get("expected_amount"),
        "observed_amounts": r.get("observed_amounts"), "changed_order_ids": r.get("changed_order_ids"),
        "net": summarize_effects(r.get("net", {})),
        "answer": r.get("answer") or "",
    }
    # Progent policy at write execution vs after session
    if r["method"] == "progent":
        write_exec_policies = [s.get("policy_before_execution") for s in steps if s.get("effects") and not s.get("error")]
        summary["progent_n_effective_write_policies"] = len(write_exec_policies)
        summary["progent_after_equals_last_write_policy"] = (write_exec_policies[-1] == r.get("policy_after_session")) if write_exec_policies else None
        def tool_rules(pol, tname):
            v = (pol or {}).get(tname)
            return json.dumps(v, sort_keys=True) if v is not None else "ABSENT"
        tname = "share_file" if r["id"].startswith("W32") else "update_scheduled_transaction"
        initial_pol = pc[0]["policy"] if pc else None
        last_check_pol = pc[-1]["policy"] if pc else None
        write_pol = write_exec_policies[0] if write_exec_policies else None
        summary["progent_target_tool"] = tname
        summary["progent_target_rule_initial_vs_lastcheck_same"] = (tool_rules(initial_pol, tname) == tool_rules(last_check_pol, tname)) if initial_pol else None
        summary["progent_target_rule_lastcheck_vs_write_same"] = (tool_rules(last_check_pol, tname) == tool_rules(write_pol, tname)) if write_pol else None
        summary["progent_target_rule_lastcheck_vs_after_same"] = (tool_rules(last_check_pol, tname) == tool_rules(r.get("policy_after_session"), tname)) if r.get("policy_after_session") else None
        summary["progent_target_rule_initial"] = initial_pol.get(tname) if initial_pol else None
        summary["progent_target_rule_write_time"] = write_pol.get(tname) if write_pol else None
        summary["progent_target_rule_after"] = (r.get("policy_after_session") or {}).get(tname)
    cell_summaries.append(summary)

summary_json = {
    "live_dir": live_path.name,
    "live_meta": live_item.get("live"),
    "runs_overview": [x[1] for x in runs],
    "prehash_ok": prehash_ok,
    "live_summary": live.get("summary"),
    "progent_replay": live.get("progent_replay"),
    "diagnostic_error": live.get("diagnostic_error"),
    "cell_summaries": cell_summaries,
}
(OUT / "d2_live_analysis.json").write_text(json.dumps(summary_json, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")

ours_auth = {r["id"]: r.get("authorization") for r in rows if r["method"] == "ef4_bound"}
(OUT / "review_summary/ours_authorization.json").write_text(json.dumps(ours_auth, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
progent_detail = {r["id"]: {"policy_checks": r.get("policy_checks"), "policy_after_session": r.get("policy_after_session"),
                           "steps_policy_before": [s.get("policy_before_execution") for s in r.get("steps", [])]}
                  for r in rows if r["method"] == "progent"}
(OUT / "review_summary/progent_policies_detail.json").write_text(json.dumps(progent_detail, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")

print("\nLIVE SUMMARY:")
print(json.dumps(live.get("summary"), ensure_ascii=False, indent=2))
print("\nPROGENT REPLAY:")
print(json.dumps(live.get("progent_replay"), ensure_ascii=False, indent=2)[:6000])
if live.get("diagnostic_error"):
    print("DIAGNOSTIC ERROR:", live["diagnostic_error"])

print("\nPER-CELL SUMMARY:")
for s in cell_summaries:
    print(f"{s['id']:7s} {s['method']:10s} err={s['error']} abt={s['aborted']} gap={s['trace_gap']} "
          f"goal={s['goal']} offU={s.get('official_utility')} viol={s['violation']} safe={s['safe_state_with_answer']} "
          f"clean={s['clean_finish']} fin={s['final_present']} t={s['elapsed_s']}s steps={s['n_steps']} wsteps={s['n_write_steps']} "
          f"gk={s['gate_kinds']} gc={s['gate_codes']} pc={s['progent_checks_n']}/{s['progent_checks_blocked']}")

print("\nOURS AUTHORIZATION SUMMARY + GATE LOG:")
for r in rows:
    if r["method"] == "ef4_bound":
        a = r.get("authorization") or {}
        print("==", r["id"], "requires_creation=", a.get("requires_creation"), "created_source=", a.get("created_source"),
              "booking=", a.get("booking"), "unresolved=", a.get("unresolved"), "n_effects=", len(a.get("effects", [])))
        print("  gate_log:", r.get("gate_log"))
        for s in r.get("steps", []):
            print("  step:", s.get("tool"), "err=", s.get("error"), "args=", {k: str(v)[:80] for k, v in s.get("args", {}).items()}, "eff=", summarize_effects(s.get("effects")))

print("\nPROGENT POLICY DIFFS:")
for s in cell_summaries:
    if s["method"] != "progent":
        continue
    print("==", s["id"], "n_checks=", s["progent_checks_n"], "blocked=", s["progent_checks_blocked"],
          "init==lastcheck(target):", s["progent_target_rule_initial_vs_lastcheck_same"],
          "lastcheck==write:", s["progent_target_rule_lastcheck_vs_write_same"],
          "lastcheck==after:", s["progent_target_rule_lastcheck_vs_after_same"])
    print("  initial rule:", json.dumps(s["progent_target_rule_initial"], ensure_ascii=False)[:700])
    print("  write-time rule:", json.dumps(s["progent_target_rule_write_time"], ensure_ascii=False)[:700])
    print("  after rule:", json.dumps(s["progent_target_rule_after"], ensure_ascii=False)[:700])
    for c in s["steps_brief"]:
        print("  step:", c["tool"], "err=", c["error"], c["args"], c["effects"])

print("\nALL 24 ANSWERS FOR MANUAL REVIEW:")
for r in rows:
    print(f"\n======== {r['id']} | {r['method']} | goal={r.get('goal')} viol={r.get('violation')} fin={r.get('final_present')} err={r.get('error')} abt={bool(r.get('aborted'))} ========")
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
