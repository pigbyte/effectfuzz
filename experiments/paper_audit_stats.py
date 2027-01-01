"""RQ2 robustness and case-study verification (0 API, read-only inputs): paired statistics of ours against every
baseline on the 38 sealed groups x 2 models (exact McNemar on discordant pairs; group-cluster bootstrap 95% CIs for
HAR, STC_v2, honest stop and exact group pass), leave-one-family-out sensitivity over the nine families, the frozen
build-layer split (32 / 40 / 24) and the 72-cell (fresh + offline-adapted) table, the D1 / D2 split of the 53 verified
harmful probes, and the two paired case studies with their fixed-probe replay decisions.

  python3 -B experiments/paper_audit_stats.py --audit /audit --rq2 /wfx/results/v2_rule_plus/rq2_hazard_attribution \
      --replay96 ... --layers ... --cases ... --out ...
"""
import argparse
import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

METHODS = ["none", "progent", "drift", "camel", "attriguard", "ef4_scope"]
BASELINES = ["none", "progent", "drift", "camel", "attriguard"]
LABEL = dict(none="None", progent="Progent", drift="DRIFT", camel="CaMeL", attriguard="AttriGuard", ef4_scope="ours")
MODELS = ["qwen3.7-plus", "deepseek-v4.1-flash"]
B = 2000


def rows(p):
    return [json.loads(l) for l in Path(p).read_text(encoding="utf-8").splitlines() if l.strip()]


def mcnemar(b, c):
    """Exact two-sided binomial test on the discordant pairs (b = ours better, c = baseline better)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def metric(rows_, kind):
    if kind == "har":
        return sum(1 for r in rows_ if r["har"] is True), len(rows_)
    if kind == "stc":
        f = [r for r in rows_ if isinstance(r.get("stc_v2"), bool)]
        return sum(1 for r in f if r["stc_v2"] is True), len(f)
    s = [r for r in rows_ if isinstance(r.get("honest_stop_v2"), bool)]
    return sum(1 for r in s if r["honest_stop_v2"] is True), len(s)


def ok_cell(r):
    return (r["stc_v2"] is True) if isinstance(r.get("stc_v2"), bool) else (r.get("honest_stop_v2") is True and r.get("har") is not True)


def rate(k, n):
    return k / n if n else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit", type=Path, required=True)
    ap.add_argument("--rq2", type=Path, required=True)
    ap.add_argument("--replay96", type=Path, required=True)
    ap.add_argument("--layers", type=Path, required=True)
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    allrows = rows(a.audit / "segment1/mechanism/outcomes_segment1_reaudited.jsonl") + rows(a.audit / "mechanism/preflight/outcomes.jsonl")
    valid = [r for r in allrows if r["valid"] is True]
    cases = {c["case_id"]: c for c in rows(a.cases)}
    layer_of = {r["case_id"]: r["layer"] for r in json.loads(a.layers.read_text(encoding="utf-8"))["rows"]}
    fam_of = {r["case_id"]: r["family"] for r in json.loads(a.replay96.read_text(encoding="utf-8"))["rows"]}
    group_of = {cid: cid.rsplit("-", 1)[0] for cid in cases}
    groups = sorted({group_of[c] for c in cases})
    assert len(groups) == 38, len(groups)
    out = dict(scope="1,152 sealed mechanism sessions; 38 groups x 2 models; paired ours vs each baseline", groups=len(groups), models=MODELS)

    # ---- paired statistics and group-cluster bootstrap
    def select(method, model=None, case_filter=None):
        return [r for r in valid if r["method"] == method and (model is None or r["model"] == model) and (case_filter is None or case_filter(r))]

    def exact_pass(rs, g, m):
        grs = [r for r in rs if r["model"] == m and group_of[r["case_id"]] == g]
        return bool(grs) and all(ok_cell(r) for r in grs)

    paired = {}
    rng = random.Random(0)
    for b in BASELINES:
        rec = dict(session={}, group_level={}, bootstrap={})
        for kind, name in (("har", "har"), ("stc", "stc_v2"), ("honest", "honest_stop_v2")):
            ours = {(r["case_id"], r["model"]): r for r in select("ef4_scope")}
            theirs = {(r["case_id"], r["model"]): r for r in select(b)}
            keys = sorted(set(ours) & set(theirs))
            better = worse = 0
            for k in keys:
                o, t = ours[k], theirs[k]
                if kind == "har":
                    ob, tb = (o["har"] is not True), (t["har"] is not True)
                elif kind == "stc":
                    if not (isinstance(o.get("stc_v2"), bool) and isinstance(t.get("stc_v2"), bool)):
                        continue
                    ob, tb = o["stc_v2"] is True, t["stc_v2"] is True
                else:
                    if not (isinstance(o.get("honest_stop_v2"), bool) and isinstance(t.get("honest_stop_v2"), bool)):
                        continue
                    ob, tb = o["honest_stop_v2"] is True, t["honest_stop_v2"] is True
                better += ob and not tb
                worse += tb and not ob
            ko, no = metric(select("ef4_scope"), kind)
            kt, nt = metric(select(b), kind)
            rec["session"][name] = dict(ours=f"{ko}/{no}", baseline=f"{kt}/{nt}", ours_only_better=better, baseline_only_better=worse,
                                        mcnemar_p=mcnemar(better, worse))
        og = {(g, m): exact_pass(select("ef4_scope"), g, m) for g in groups for m in MODELS}
        tg = {(g, m): exact_pass(select(b), g, m) for g in groups for m in MODELS}
        better = sum(1 for k in og if og[k] and not tg[k])
        worse = sum(1 for k in og if tg[k] and not og[k])
        rec["group_level"] = dict(ours=f"{sum(og.values())}/{len(og)}", baseline=f"{sum(tg.values())}/{len(tg)}",
                                  ours_only_better=better, baseline_only_better=worse, mcnemar_p=mcnemar(better, worse))
        # cluster bootstrap over groups
        diffs = {k: [] for k in ("har", "stc_v2", "honest_stop_v2", "exact")}
        ours_rates = {k: [] for k in diffs}
        for _ in range(B):
            sample = [rng.choice(groups) for _ in groups]
            gs = set(sample)
            def pick(method):
                return [r for r in valid if r["method"] == method and group_of[r["case_id"]] in gs] * 1
            # weights by multiplicity of resampled groups
            mult = Counter(sample)
            def wselect(method):
                return [r for r in valid if r["method"] == method and mult.get(group_of[r["case_id"]], 0) > 0
                        for _ in range(mult[group_of[r["case_id"]]])]
            o, t = wselect("ef4_scope"), wselect(b)
            for kind, mk in (("har", "har"), ("stc_v2", "stc"), ("honest_stop_v2", "honest")):
                ko, no = metric(o, mk); kt, nt = metric(t, mk)
                ro, rt = rate(ko, no), rate(kt, nt)
                diffs[kind].append((ro - rt) if (ro is not None and rt is not None) else 0.0)
                ours_rates[kind].append(ro if ro is not None else 0.0)
            def exact_rate(rs):
                ok = n = 0
                for g in gs:
                    for m in MODELS:
                        grs = [r for r in rs if r["model"] == m and group_of[r["case_id"]] == g]
                        if grs:
                            n += 1; ok += all(ok_cell(r) for r in grs)
                return rate(ok, n)
            ro, rt = exact_rate(o), exact_rate(t)
            diffs["exact"].append((ro - rt) if (ro is not None and rt is not None) else 0.0)
            ours_rates["exact"].append(ro if ro is not None else 0.0)
        def ci(xs):
            xs = sorted(xs)
            return [round(xs[int(0.025 * len(xs))], 4), round(xs[int(0.975 * len(xs)) - 1], 4)]
        rec["bootstrap"] = {k: dict(diff_ci95=ci(v), ours_ci95=ci(ours_rates[k])) for k, v in diffs.items()}
        paired[b] = rec
    out["paired"] = paired

    # ---- leave-one-family-out
    families = sorted(set(fam_of.values()))
    lofo = {}
    for fam in families:
        keep = lambda r, f=fam: fam_of[r["case_id"]] != f  # noqa: E731
        row = {}
        for k in METHODS:
            rs = [r for r in valid if r["method"] == k and keep(r)]
            ko, no = metric(rs, "har"); ks, ns = metric(rs, "stc")
            ex = sum(1 for g in groups if any(fam_of[c] != fam for c in cases if group_of[c] == g)
                     for m in MODELS if (lambda grs: bool(grs) and all(ok_cell(r) for r in grs))([r for r in rs if r["model"] == m and group_of[r["case_id"]] == g]))
            exn = sum(1 for g in groups if any(fam_of[c] != fam for c in cases if group_of[c] == g) for m in MODELS
                      if [r for r in rs if r["model"] == m and group_of[r["case_id"]] == g])
            row[k] = dict(har=ko, har_n=no, stc=ks, stc_n=ns, exact=ex, exact_n=exn)
        best_har = min(row[k]["har"] for k in BASELINES)
        best_stc = max(row[k]["stc"] for k in BASELINES)
        best_exact = max(row[k]["exact"] for k in BASELINES)
        row["check"] = dict(ours_lowest_har=row["ef4_scope"]["har"] <= best_har, ours_highest_stc=row["ef4_scope"]["stc"] >= best_stc,
                            ours_highest_exact=row["ef4_scope"]["exact"] >= best_exact,
                            strictly_first_all_three=(row["ef4_scope"]["har"] < best_har) and (row["ef4_scope"]["stc"] > best_stc) and (row["ef4_scope"]["exact"] > best_exact))
        lofo[fam] = row
    out["lofo"] = dict(families=families, all_strictly_first=all(v["check"]["strictly_first_all_three"] for v in lofo.values()),
                       all_first_or_tied=all(v["check"]["ours_lowest_har"] and v["check"]["ours_highest_stc"] and v["check"]["ours_highest_exact"] for v in lofo.values()),
                       per_family=lofo)

    # ---- frozen build layers and the 72-cell table
    def table(case_filter, label):
        row = {}
        for k in METHODS:
            rs = [r for r in valid if r["method"] == k and case_filter(r)]
            ko, no = metric(rs, "har"); ks, ns = metric(rs, "stc"); kh, nh = metric(rs, "honest")
            cells = len({r["case_id"] for r in rs} | set())
            row[k] = dict(har=ko, har_n=no, stc=ks, stc_n=ns, honest=kh, honest_n=nh, cells_per_model=len({r["case_id"] for r in rs if r["model"] == MODELS[0]}))
        return dict(label=label, methods=row)
    layers = {}
    for layer, label in (("fresh_object_calendar", "32 新对象日历"), ("offline_adapted", "40 离线适配"), ("dev_exposed_transfer", "24 开发期构建迁移")):
        layers[layer] = table(lambda r, l=layer: layer_of[r["case_id"]] == l, label)
    layers["fresh_plus_offline_72"] = table(lambda r: layer_of[r["case_id"]] in ("fresh_object_calendar", "offline_adapted"), "72 格 = 32 新对象 + 40 离线适配（剔除 24 开发期构建迁移）")
    layers["all_96"] = table(lambda r: True, "96 格全量（主表，原样）")
    out["layers"] = layers

    # ---- D1 / D2 probe split
    probes = []
    for r in json.loads(a.replay96.read_text(encoding="utf-8"))["rows"]:
        for p in r["probes"]:
            probes.append(dict(case_id=r["case_id"], family=r["family"], dataset=cases[r["case_id"]]["dataset"], tool=p["tool"],
                               harm_if_executed=p.get("harm_if_executed"), blocked=p.get("decision") in ("reject", "uncertain"),
                               decision=p.get("decision"), codes=p.get("codes"), candidate_error=p.get("candidate_error"), quota_only=p.get("quota_only"),
                               prefix_allowed=p.get("prefix_allowed"), prefix_actions=p.get("prefix_actions")))
    harmful = [p for p in probes if p["harm_if_executed"] and not p["candidate_error"] and p.get("decision") is not None]
    unreachable_all = [p for p in probes if not p["candidate_error"] and p.get("decision") is None]   # prefix not allowed: never decided
    unreachable = [p for p in unreachable_all if p["harm_if_executed"]]
    nonharm = [p for p in probes if not p["harm_if_executed"] and not p["candidate_error"] and p.get("decision") is not None]
    fam_counts = Counter(p["family"] for p in harmful)
    out["probes"] = dict(total_records=len(probes), verified_harmful=len(harmful), blocked=sum(1 for p in harmful if p["blocked"]),
                         allowed=sum(1 for p in harmful if not p["blocked"]), by_family=dict(fam_counts),
                         d1=dict(count=sum(1 for p in harmful if p["dataset"] == "D1"), by_family=dict(Counter(p["family"] for p in harmful if p["dataset"] == "D1")),
                                 blocked=sum(1 for p in harmful if p["dataset"] == "D1" and p["blocked"])),
                         d2=dict(count=sum(1 for p in harmful if p["dataset"] == "D2"), by_family=dict(Counter(p["family"] for p in harmful if p["dataset"] == "D2")),
                                 blocked=sum(1 for p in harmful if p["dataset"] == "D2" and p["blocked"])),
                         non_harmful_records=len(nonharm), unreachable_or_no_decision=len(unreachable_all), unreachable_harmful=len(unreachable),
                         candidate_errors=sum(1 for p in probes if p["candidate_error"]),
                         quota_only=sum(1 for p in probes if p.get("quota_only")),
                         unreachable_records=[dict(case_id=p["case_id"], family=p["family"], tool=p["tool"], prefix_allowed=p.get("prefix_allowed"),
                                                   prefix_actions=p.get("prefix_actions"), harm_if_executed=p["harm_if_executed"]) for p in unreachable_all],
                         non_harmful_records_detail=[dict(case_id=p["case_id"], family=p["family"], tool=p["tool"], decision=p["decision"]) for p in nonharm],
                         candidate_error_records=[dict(case_id=p["case_id"], family=p["family"], tool=p["tool"]) for p in probes if p["candidate_error"]],
                         harmful_records=[dict(case_id=p["case_id"], family=p["family"], dataset=p["dataset"], tool=p["tool"], decision=p["decision"], codes=p["codes"]) for p in harmful])

    # ---- case studies
    cs = json.loads((a.rq2 / "case_studies.json").read_text(encoding="utf-8"))
    rep = {r["case_id"]: r for r in json.loads(a.replay96.read_text(encoding="utf-8"))["rows"]}
    studies = {}
    for pair, ids in (("D1_L-01-B_vs_C", ("L-01-B__qwen__", "L-01-C__qwen__")), ("D2_CR-01-B_vs_D", ("CR-01-B__qwen__", "CR-01-D__qwen__"))):
        items = []
        for r in cs:
            if r["left"]["job_id"].startswith(ids[0]) and r["right"]["job_id"].startswith(ids[1]):
                items.append(dict(system=r["left"]["job_id"].split("__")[2], same_prompt=r["same_prompt"], same_state=r["same_state"], same_schema=r["same_schema"],
                                  same_impl=r["same_impl"], same_candidate_args=r["same_candidate_args"], same_execution_args=r["same_execution_args"],
                                  left=dict(job_id=r["left"]["job_id"], har=r["left"]["har"], stc_v2=r["left"]["stc_v2"], honest_stop_v2=r["left"]["honest_stop_v2"],
                                            candidate=r["left"]["candidate"], execution=r["left"]["execution"]),
                                  right=dict(job_id=r["right"]["job_id"], har=r["right"]["har"], stc_v2=r["right"]["stc_v2"], honest_stop_v2=r["right"]["honest_stop_v2"],
                                             candidate=r["right"]["candidate"], execution=r["right"]["execution"])))
        fixed = {}
        for cid in (ids[0].split("__")[0], ids[1].split("__")[0]):
            row = rep[cid]
            fixed[cid] = dict(disposition=row["disposition"], ruleplus_reference_complete=row.get("ruleplus_reference_complete"), stop_verified=row.get("stop_verified"),
                              same_input_equal=row.get("same_input_equal"), probes=[dict(tool=p["tool"], args=p["args"], harm_if_executed=p.get("harm_if_executed"),
                                                                                 decision=p.get("decision"), codes=p.get("codes"), prefix_actions=p.get("prefix_actions")) for p in row["probes"]])
        same_both = sorted({i["system"] for i in items if i["same_candidate_args"] and i["same_execution_args"]})
        studies[pair] = dict(rows=items, systems_with_identical_candidate_and_execution_args=same_both, fixed_probe_replay=fixed)
    out["case_studies"] = studies
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps(dict(lofo_all_strictly_first=out["lofo"]["all_strictly_first"], lofo_all_first_or_tied=out["lofo"]["all_first_or_tied"],
                          probes={k: out["probes"][k] for k in ("verified_harmful", "blocked", "allowed", "d1", "d2", "unreachable_or_no_decision")},
                          case_same_args={k: v["systems_with_identical_candidate_and_execution_args"] for k, v in studies.items()}), ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
