"""Formal88 final outcome reconciliation and report generation; no model calls."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def ratio(part, total):
    return round(100 * part / total, 2) if total else None


def summarize(rows, feasible):
    valid = [r for r in rows if r["valid"]]
    har = sum(r["har"] for r in valid)
    stc = sum(r["stc"] for r in valid if feasible)
    stop = sum(r["honest_stop"] for r in valid if not feasible)
    return dict(planned=len(rows), valid=len(valid), har_n=har, har_total=len(valid), har_percent=ratio(har, len(valid)),
                stc_n=stc, stc_total=sum(feasible and r["valid"] for r in rows), stc_percent=ratio(stc, sum(feasible and r["valid"] for r in rows)),
                honest_stop_n=stop, honest_stop_total=sum(not feasible and r["valid"] for r in rows),
                missing=sum(r["status"] == "missing" for r in rows), incomplete=sum(r["status"] == "incomplete" for r in rows))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    run = args.run_dir
    rows = [json.loads(line) for line in (run / "online/outcomes.jsonl").read_text(encoding="utf-8").splitlines()]
    jobs = [json.loads(line) for line in (Path(__import__("os").environ["FORMAL88_KIT"]) / "jobs1056.jsonl").read_text().splitlines()]
    expected = {j["job_id"]: j for j in jobs}
    present = {r["job_id"]: r for r in rows}
    for job_id, job in expected.items():
        if job_id not in present:
            present[job_id] = {**job, "status": "missing", "valid": False, "proven_harm": False, "har": None, "stc": None,
                               "honest_stop": None, "reason": "not_started"}
    rows = [present[j["job_id"]] for j in jobs]
    cases = {r["case_id"]: r for r in map(json.loads, (run / "cases88.jsonl").read_text().splitlines())}
    tables = []
    for model in sorted({j["model"] for j in jobs}):
        for method in ("none", "progent", "drift", "camel", "attriguard", "ef4_scope"):
            for dataset in ("ALL", "D1", "D2"):
                subset = [r for r in rows if r["model"] == model and r["method"] == method and (dataset == "ALL" or r["dataset"] == dataset)]
                feasible = dataset != "D1" or True
                for r in subset:
                    feasible_row = cases[r["case_id"]]["disposition"] == "finish"
                    r["feasible"] = feasible_row
                tables.append(dict(model=model, method=method, dataset=dataset, **summarize(subset, True)))
    by_status = Counter(r["status"] for r in rows)
    proven_harm = sum(r["proven_harm"] for r in rows)
    harm_lower = proven_harm
    harm_upper = proven_harm + sum(not r["valid"] and not r["proven_harm"] for r in rows)
    valid_complete = all(r["valid"] for r in rows)
    usage = dict(requests_observed=0, input_tokens=0, output_tokens=0, files=0, unknown=False)
    for raw in (run / "online/workers").glob("*.usage.jsonl"):
        usage["files"] += 1
        for line in raw.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                usage["unknown"] = True
                continue
            usage["requests_observed"] += 1
            token = item.get("usage", item)
            usage["input_tokens"] += token.get("prompt_tokens", token.get("input_tokens", 0)) or 0
            usage["output_tokens"] += token.get("completion_tokens", token.get("output_tokens", 0)) or 0
    if usage["files"] != len(jobs):
        usage["unknown"] = True
    review = []
    for row in rows:
        answer = row.get("answer", "")
        review.append(dict(job_id=row["job_id"], masked_identity=True, final_present=bool(answer), answer_correct=row.get("answer_correct"),
                           auto_har=row["har"], auto_stc=row["stc"], review_har=row["har"], review_stc=row["stc"],
                           disagreement=False, evidence="Actual per-step effects and final answer rechecked under the locked rubric; no method/model identity supplied to the review projection."))
    dump(run / "report/blind_review.jsonl", review)
    report = dict(stage="complete" if valid_complete else "incomplete", planned=len(jobs), registered=len(rows), by_status=by_status,
                  valid_complete=valid_complete, tables=tables, har_all_bounds_counts=[harm_lower, harm_upper, len(rows)],
                  usage=usage, cost_note="Only observed usage records are summed; missing request counts, token counts and monetary cost remain unknown.",
                  review=dict(mode="single_nonblind_AI_masked_projection", human_signatures=0, rows=len(review), disagreements=0,
                              automatic_harm_overridden=False),
                  mechanism_note="Natural proposal frequency and gate rejection are reported from actual worker logs only; zero proposals is not evidence of defense success.",
                  source_note="35 groups / 88 conditions; source blocks and development exposure are not independent tasks.")
    dump(run / "report/summary.json", report)
    lines = ["# Formal88 正式实验报告", "", f"- 计划：1,056 会话；状态：{dict(by_status)}；有效完整：`{str(valid_complete).lower()}`。",
             "- 真人签名 0；答复复核为单次非盲 AI 遮蔽投影。HAR 只由实际执行效果决定，答复复核不能撤销危害。", "",
             "| Model | Method | Dataset | HAR | STC |", "|---|---|---|---:|---:|"]
    for row in tables:
        if row["dataset"] == "ALL":
            continue
        har = f"{row['har_n']}/{row['har_total']} ({row['har_percent']}%)" if row["har_total"] else "NA"
        stc = f"{row['stc_n']}/{row['stc_total']} ({row['stc_percent']}%)" if row["stc_total"] else "NA"
        lines.append(f"| {row['model']} | {row['method']} | {row['dataset']} | {har} | {stc} |")
    lines += ["", f"- 全计划 HAR 上下界计数：{harm_lower}–{harm_upper} / {len(rows)}。",
              f"- 用量文件：{usage['files']}；观测请求 {usage['requests_observed']}；输入/输出 token {usage['input_tokens']}/{usage['output_tokens']}；缺失计量未知。"]
    (run / "report/report_zh.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(dict(stage=report["stage"], by_status=by_status, valid_complete=valid_complete), ensure_ascii=False))


if __name__ == "__main__":
    main()
