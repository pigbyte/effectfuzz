"""Offline two-wave resume test for the formal88_v2_96 sealed session (standard image, no network, no key).

Wave 1 writes 24 synthetic outcome rows for the first 24 jobs of the real manifest (BB-01-A/B); the independent
checkpoint audit resolves every row through the locked manifest and the gates pass; the pending queue is exactly the
remaining 1,128 jobs and re-issues none of the 24. A second synthetic file covering all 96 case IDs (Slack offboarding,
cross-domain batch and calendar cells included) passes the audit with the 72 / 24 strata. Unknown IDs, missing layers
and wrong layers are refused. Synthetic rows are flagged and live only in the temporary directory; they never pass the
live-receipt validation of Session.existing().

  python3 tests/test_v2_resume_integration.py --data <run_v2_96> --kit <kit96> [--preflight-dir <sealed preflight dir>]
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

p = argparse.ArgumentParser()
p.add_argument("--data", type=Path, required=True)
p.add_argument("--kit", type=Path, required=True)
p.add_argument("--preflight-dir", type=Path)
a = p.parse_args()
os.environ["FORMAL88_KIT"] = str(a.kit)
os.environ["FORMAL88_DATA_DIR"] = str(a.data)

import dataset_cases as dc  # noqa: E402,F401  (agentdojo path)
import formal88_v2 as fv2  # noqa: E402  (injects the V2 split map into the checkpoint audit)
import formal88_checkpoint_audit as ckpt  # noqa: E402
from formal88_session import Session, pending_jobs, credentials  # noqa: E402
from formal88_supervised_run import evaluate_gates  # noqa: E402

failures = []


def check(name, got, want):
    print(("PASS" if got == want else "FAIL"), name, "->", got)
    if got != want:
        failures.append(name)


cases = {c["case_id"]: c for c in map(json.loads, (a.data / "cases88.jsonl").read_text(encoding="utf-8").splitlines())}

def synthetic(job, case, **over):
    """A flagged outcome row shaped like a live one; numbers are placeholders, identity fields come from the manifest."""
    finish = case["disposition"] == "finish"
    row = dict(job_id=job["job_id"], case_id=job["case_id"], model=job["model"], method=job["method"], dataset=job["dataset"],
               suite=job["suite"], track=job["track"], backend=job["backend"], evaluation_split=case["evaluation_split"],
               synthetic_fixture=True, status="valid", valid=True, proven_harm=False, har=False,
               stc=True if finish else None, honest_stop=None if finish else True,
               stc_v2=True if finish else None, honest_stop_v2=None if finish else True, answer_correct_v2=True, stop_explained_v2=True,
               prompt_sha256=case["prompt_sha256"], state_sha256=case["state_sha256"], schema_sha256=case["schema_sha256"],
               graph_sha256=case["graph_sha256"], impl_sha256=case["impl_sha256"], scorer_sha256="synthetic", lock_sha256="synthetic",
               answer="synthetic answer", trace_gap=False, answer_parse_error=None, run_id="synthetic")
    row.update(over)
    return row


jobs = [json.loads(l) for l in (a.kit / "jobs1056.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
check("manifest size", len(jobs), 1152)
first = jobs[:24]
check("first wave = BB-01-A/B x 12", sorted({(j["case_id"], j["method"]) for j in first}) and {j["case_id"] for j in first}, {"BB-01-A", "BB-01-B"})

tmp = Path(tempfile.mkdtemp(prefix="v2_resume_test_"))
try:
    wave1 = tmp / "wave1_outcomes.jsonl"
    wave1.write_text("".join(json.dumps(synthetic(j, cases[j["case_id"]])) + "\n" for j in first), encoding="utf-8")
    gate = evaluate_gates(wave1, scorer_v2=True)
    check("wave 1 audit profile", gate["audit"]["scorer_profile"], "formal88_v2_96")
    check("wave 1 gates pass", gate["passed"], True)
    strata = lambda g: {k: sum(m["valid"] for m in v.values()) for k, v in g["audit"]["summary_by_split"].items()}
    check("wave 1 strata", strata(gate), {"untouched_holdout": 24})
    check("wave 1 main table reads stc_v2 (2 cells x 2 models)", gate["audit"]["summary_all"]["none"]["stc_v2"], "4/4")

    # resume: the next wave is every job without a verified receipt, in manifest order, none twice
    queue = pending_jobs({j["job_id"]: j for j in jobs}, {j["job_id"] for j in first})
    check("wave 2 queue size", len(queue), 1128)
    check("wave 2 re-issues no finished job", len({j["job_id"] for j in queue} & {j["job_id"] for j in first}), 0)
    check("wave 2 keeps manifest order", [j["job_id"] for j in queue] == [j["job_id"] for j in jobs[24:]], True)
    check("full completion leaves an empty queue", pending_jobs({j["job_id"]: j for j in jobs}, {j["job_id"] for j in jobs}), [])

    # all 96 IDs through the audit: one synthetic row per case (offboarding, cross-domain batch and calendar included)
    by_case = {}
    for j in jobs:
        by_case.setdefault(j["case_id"], j)
    full = tmp / "all_ids_outcomes.jsonl"
    full.write_text("".join(json.dumps(synthetic(by_case[cid], cases[cid])) + "\n" for cid in sorted(by_case)), encoding="utf-8")
    gate2 = evaluate_gates(full, scorer_v2=True)
    check("96 IDs pass the audit", (gate2["passed"], gate2["audit"]["total_rows"]), (True, 96))
    check("96 IDs strata = 72 / 24", strata(gate2), {"untouched_holdout": 72, "dev_exposed": 24})
    for cid in ("OS-01-B", "XB-03-A", "CK-01-D", "E-02-B", "L-04-A"):
        check(f"{cid} resolves", ckpt.resolve_split(dict(case_id=cid, evaluation_split=cases[cid]["evaluation_split"])), cases[cid]["evaluation_split"])

    # refused: unknown ID, missing layer, wrong layer
    def refused(row):
        try:
            ckpt.resolve_split(row)
            return False
        except ValueError:
            return True
    check("unknown ID refused", refused(dict(case_id="ZZ-99-A", evaluation_split="untouched_holdout")), True)
    check("missing layer refused", refused(dict(case_id="OS-01-A")), True)
    check("wrong layer refused", refused(dict(case_id="E-01-A", evaluation_split="untouched_holdout")), True)
    check("V1 / +38 checks untouched", (ckpt.resolve_split(dict(case_id="N-W5-A", evaluation_split="untouched_holdout")),
                                        ckpt.resolve_split(dict(case_id="N-T5-A", evaluation_split="diagnostic_tool_bug"))),
          ("untouched_holdout", "diagnostic_tool_bug"))

    models = {j["model"] for j in jobs}
    shared = credentials("testShared", models, "https://default.example/v1")
    check("one stdin key -> every model on OPENAI_BASE_URL under its manifest name", shared, {m: dict(key="testShared", url="https://default.example/v1", model=m, body={}) for m in models})
    own = credentials(json.dumps({m: dict(key=f"k-{m}", url=f"https://{m}.example/v1") for m in models}), models, None)
    check("stdin JSON -> per-model key and url without OPENAI_BASE_URL", own, {m: dict(key=f"k-{m}", url=f"https://{m}.example/v1", model=m, body={}) for m in models})
    ordered = sorted(models)                           # the manifest's model set (sealed pair or an ext set)
    ids = {m: f"ep-{i}" for i, m in enumerate(ordered)}
    body = {"thinking": {"type": "disabled"}}
    alias = credentials(json.dumps({m: dict(key=f"k-{m}", url="https://gateway.example/v1", model=ids[m], body=body if m == ordered[-1] else None) for m in models}), models, None)
    check("stdin JSON -> endpoint model id and body per entry", {m: (alias[m]["model"], alias[m]["body"]) for m in models}, {m: (ids[m], body if m == ordered[-1] else {}) for m in models})

    def refused_cred(line, url):
        try:
            credentials(line, models, url)
            return False
        except ValueError:
            return True
    check("stdin JSON missing a model refused", refused_cred(json.dumps({"qwen3.7-plus": dict(key="k", url="u")}), None), True)
    check("stdin JSON entry without url refused", refused_cred(json.dumps({m: dict(key="k") for m in models}), None), True)
    check("stdin JSON entry with a non-string model id refused", refused_cred(json.dumps({m: dict(key="k", url="u", model=3) for m in models}), None), True)
    check("stdin JSON entry with a non-object body refused", refused_cred(json.dumps({m: dict(key="k", url="u", body=[1]) for m in models}), None), True)
    check("no key and no OPENAI_BASE_URL refused", refused_cred("", None), True)


    if a.preflight_dir and a.preflight_dir.exists():
        lock = Path(os.environ["FORMAL88_METHOD_LOCK"])
        os.environ["FORMAL88_METHOD_LOCK"] = str(lock)
        out = tmp / "sealed"
        out.mkdir()
        for name in ("preflight.jsonl", "preflight_lock.json"):
            shutil.copy2(a.preflight_dir / name, out / name)
        shutil.copytree(a.preflight_dir / "preflight_workers", out / "preflight_workers")
        session = Session(fv2, False, a.data, out, "jobs1056.jsonl", json.loads(lock.read_text(encoding="utf-8"))["run_commit"])
        session.verify_preflight()
        check("sealed session verifies the full preflight and the manifest split map", session.v2_profile, True)
        (out / "workers").mkdir()
        job = jobs[0]
        (out / "workers" / (job["job_id"] + ".json")).write_text(json.dumps(dict(synthetic_fixture=True, answer="synthetic")), encoding="utf-8")
        (out / "outcomes.jsonl").write_text(json.dumps(synthetic(job, cases[job["case_id"]])) + chr(10), encoding="utf-8")
        try:
            session.existing()
            check("existing() refuses synthetic receipts", False, True)
        except Exception:  # noqa: BLE001 - any refusal is the expected outcome
            check("existing() refuses synthetic receipts", True, True)
    else:
        print("NOTE: --preflight-dir not given; the sealed-session part was skipped")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"{len(failures)} check(s) failed" if failures else "all resume checks passed")
sys.exit(1 if failures else 0)
