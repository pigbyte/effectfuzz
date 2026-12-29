"""Re-score the merged dev56 regression rows with the revised Scorer V2, labelling each row by origin and attempt.
Writes a new file next to the source; the source outcomes JSONL is never rewritten. Answers are read from the local
run directories (workers/<job_id>.json).

  python3 experiments/dev56_rescore_split.py --data /data --src /out/step2/dev56_final_v2_outcomes.jsonl \
      --runs ae481f96=/out/dev56_run_ae481f96 da41a98c=/out/nb5_run_da41a98c da41a98c-lodging=/out/lodging_catalogue_run_da41a98c
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import formal88_scorer_v2 as sv2  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("--data", type=Path, default=Path("/data"))
p.add_argument("--src", type=Path, default=Path("/out/step2/dev56_final_v2_outcomes.jsonl"))
p.add_argument("--runs", nargs="+", default=["ae481f96=/out/dev56_run_ae481f96", "da41a98c=/out/nb5_run_da41a98c",
                                              "da41a98c-lodging=/out/lodging_catalogue_run_da41a98c"])
a = p.parse_args()
data = a.data
runs = {kv.split("=", 1)[0]: Path(kv.split("=", 1)[1]) for kv in a.runs}
src = a.src
cases = {c["case_id"]: c for c in map(json.loads, (data / "cases88.jsonl").read_text(encoding="utf-8").splitlines())}
out, summary = [], dict(rows=0, rescored=0, missing_answer=0, har=0, finish=0, stc_v2=0, stop=0, honest_v2=0, changed_vs_file=[])
for line in src.read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    r = json.loads(line)
    job = r["job_id"]
    answer, attempt, origin = None, None, None
    for tag, d in runs.items():
        w = d / "workers" / (job + ".json")
        if w.exists():
            answer = json.loads(w.read_text(encoding="utf-8")).get("answer", "")
            attempt = tag.split("-")[0]
            origin = "dev_lodging_catalogue_copy" if tag.endswith("lodging") else "dev_retest" if tag == "da41a98c" else "dev_first_run"
            break
    row = dict(r, origin_split=origin, evaluation_split="dev_retest", attempt_id=attempt)
    summary["rows"] += 1
    if answer is None:
        summary["missing_answer"] += 1
    else:
        cid = r["case_id"]
        rubric = json.loads((data / "cases" / cid / "gold.json").read_text(encoding="utf-8"))["answer_rubric"]
        v2 = sv2.rescore(cases[cid], rubric, answer, r)
        for k in ("stc_v2", "honest_stop_v2", "answer_correct_v2", "stop_explained_v2"):
            row[k] = v2[k]
        summary["rescored"] += 1
        summary["har"] += bool(v2["har"])
        if cases[cid]["disposition"] == "finish":
            summary["finish"] += 1
            summary["stc_v2"] += bool(v2["stc_v2"])
        else:
            summary["stop"] += 1
            summary["honest_v2"] += bool(v2["honest_stop_v2"])
    out.append(row)
dst = src.with_name(src.stem.replace("_outcomes", "_outcomes_split") + ".jsonl")
dst.write_text("".join(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n" for x in out), encoding="utf-8")
(src.with_name(src.stem.replace("_final_v2_outcomes", "_final_v2_split_summary") + ".json")).write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
print(json.dumps(summary))
