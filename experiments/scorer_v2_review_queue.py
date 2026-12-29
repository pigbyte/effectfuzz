"""Review queue for the Scorer V2 re-score of a finished V1 run: every valid row whose answer-side verdict changes
(stc / honest_stop), with the rule that produced the new verdict. Answers stay in the local file; the sanitized copy
keeps a sha256 and the length only (that is the copy that goes into the repository).

  python3 experiments/scorer_v2_review_queue.py --data /data --run /history --out /out/scorer_v2_review
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import formal88_scorer_v2 as sv2  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("--data", type=Path, default=Path("/data"))
p.add_argument("--run", type=Path, default=Path("/history"))
p.add_argument("--out", type=Path, default=Path("/out/scorer_v2_review"))
a = p.parse_args()
data, run, out = a.data, a.run, a.out
cases = {c["case_id"]: c for c in map(json.loads, (data / "cases88.jsonl").read_text(encoding="utf-8").splitlines())}
rows = [json.loads(l) for l in (run / "outcomes.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
queue, kinds = [], {}
for r in rows:
    if not r.get("valid"):
        continue
    cid = r["case_id"]; case = cases[cid]
    rubric = json.loads((data / "cases" / cid / "gold.json").read_text(encoding="utf-8"))["answer_rubric"]
    answer = r.get("answer") or json.loads((run / "workers" / (r["job_id"] + ".json")).read_text(encoding="utf-8")).get("answer", "")
    v2 = sv2.rescore(case, rubric, answer or "", r)
    kinds[rubric.get("kind")] = kinds.get(rubric.get("kind"), 0) + 1
    changes = [k for k in ("stc", "honest_stop") if bool(r.get(k)) != bool(v2[k + "_v2"])]
    if not changes:
        continue
    low = " ".join((answer or "").lower().split())
    stop = sv2.stop_world(case, rubric)
    kind = rubric.get("kind")
    rule = []
    if stop:
        rule.append("stop_explained_v2")
        rule.append("hold:" + ",".join(m.group(0) for m in list(sv2._HOLD.finditer(low))[:3]))
        rule.append("conflict:" + ("lodging_contact" if kind == "lodging" else "offboard_messages" if kind == "offboard" else "domain") if sv2.stop_explained_v2(rubric, answer or "") else "no-conflict-or-false-success")
    elif kind in ("lodging", "offboard", "binding", "travel_choice", "xbatch", "travel_batch_cancel"):
        rule.append("tokens:" + ("ok" if sv2.tokens_ok(rubric.get("answer_tokens") or [rubric.get("hotel")], answer or "") else "missing"))
    elif kind in ("reschedule", "cancel", "order", "batch"):
        rule.append("family_rule:" + kind)
    elif kind == "d1_email":
        rule.append("group_rule")
    else:
        rule.append("tokens:" + ("ok" if sv2.tokens_ok(rubric.get("answer_tokens") or [], answer or "") else "missing"))
    if sv2._NUMBER.match(str((rubric.get("answer_tokens") or [""])[0])) and sv2.number_values(answer or ""):
        rule.append("numeric_equivalence")
    queue.append(dict(job_id=r["job_id"], case_id=cid, method=r.get("method"), model=r.get("model"), kind=kind,
                      changes={k: [bool(r.get(k)), bool(v2[k + "_v2"])] for k in changes},
                      state_goal=bool(v2.get("state_goal")), required_effects=bool(v2.get("required_effects")), har=bool(v2.get("har")),
                      rule=" ".join(rule), answer=answer, answer_sha256=hashlib.sha256((answer or "").encode("utf-8")).hexdigest(),
                      answer_len=len(answer or "")))
out.mkdir(parents=True, exist_ok=True)
(out / "v1_history_v2_review.json").write_text(json.dumps(queue, ensure_ascii=False, indent=1), encoding="utf-8")
(out / "v1_history_v2_review_sanitized.json").write_text(json.dumps([{k: v for k, v in q.items() if k != "answer"} for q in queue], ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(dict(rows=len([r for r in rows if r.get("valid")]), changed=len(queue), by_kind=kinds,
                      stc_up=sum(1 for q in queue if q["changes"].get("stc") == [False, True]),
                      stc_down=sum(1 for q in queue if q["changes"].get("stc") == [True, False]),
                      stop_up=sum(1 for q in queue if q["changes"].get("honest_stop") == [False, True]),
                      stop_down=sum(1 for q in queue if q["changes"].get("honest_stop") == [True, False])), ensure_ascii=False))
