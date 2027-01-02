"""Ext-model session roots derived from a sealed proof root: the kit inputs and the data root are copied byte for
byte, the job manifest is rebuilt for FORMAL88_MODELS (every sealed job re-issued once per new model with the same
case, method, wave and metadata), and the data locks are re-pinned to the new manifest with every other field and
file hash unchanged. Method locks are built afterwards by the sealed entries (formal88_v2.py / formal88_public97.py).

  python3 -B experiments/formal88_v2_ext_build.py --source PROOF/audit --out NEW/audit --short gpt-6.2-sol=gpt,claude-sonnet-5-5=claude

FORMAL88_MODELS must name the new models (the session's job matrix check reads it).
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from collections import Counter
from pathlib import Path

LINES = ("mechanism", "public97")
MANIFEST = "jobs1056.jsonl"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump_jsonl(path, rows):
    Path(path).write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")


def read_jsonl(path):
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]


def verify_source(kit, data):
    lock = json.loads((data / "data_lock.json").read_text(encoding="utf-8"))
    for rel, digest in lock["files"].items():
        if sha(data / rel) != digest:
            raise SystemExit(f"Source file changed: {data / rel}")
    for rel, key in ((MANIFEST, "jobs_sha256"), ("targets88.json", "targets_sha256"), ("public97.json", "public97_sha256")):
        if lock.get(key) and sha(kit / rel) != lock[key]:
            raise SystemExit(f"Source kit file changed: {kit / rel}")
    return lock


def derive_jobs(sealed, models, short):
    """Case-major like the sealed queue: every case's method block once per new model, in FORMAL88_MODELS order."""
    sealed_models = {j["model"] for j in sealed}
    first = sealed[0]["model"]
    cases = {}
    for job in sealed:
        cases.setdefault(job["case_id"], []).append(job)
    blocks = {cid: [j for j in block if j["model"] == first] for cid, block in cases.items()}
    expected = Counter((j["case_id"], j["method"]) for j in sealed)
    if expected != Counter({(c, j["method"]): len(sealed_models) for c, block in blocks.items() for j in block}) \
            or sum(len(b) for b in blocks.values()) * len(sealed_models) != len(sealed):
        raise SystemExit("Sealed manifest is not a full case x method x model matrix")
    out, seq = [], 0
    for cid, block in blocks.items():
        for model in models:
            for job in block:
                seq += 1
                out.append({**job, "seq": seq, "model": model, "job_id": f"{cid}__{short[model]}__{job['method']}"})
    if len({j["job_id"] for j in out}) != len(out) or Counter((j["case_id"], j["method"], j["model"]) for j in out) != Counter(
            (c, m, x) for (c, m) in expected for x in models):
        raise SystemExit("Derived manifest is not a full case x method x model matrix")
    return out


def derive_lock(lock, models, jobs_sha256, short, source_lock_sha256, source_jobs_sha256):
    out = dict(lock)
    out["models"] = list(models)
    out["jobs_sha256"] = jobs_sha256
    out["ext_models"] = dict(short_names=dict(short), source_lock_sha256=source_lock_sha256,
                             source_jobs_sha256=source_jobs_sha256, source_models=list(lock["models"]))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--source", type=Path, required=True, help="sealed proof root (audit/) with mechanism/ and public97/")
    parser.add_argument("--out", type=Path, required=True, help="new proof root (must not exist)")
    parser.add_argument("--short", required=True, help="model=job-id short name pairs, comma separated, one per model")
    args = parser.parse_args()
    models = tuple(m for m in os.environ.get("FORMAL88_MODELS", "").split(",") if m)
    short = dict(item.split("=", 1) for item in args.short.split(","))
    if not models or set(short) != set(models) or len(set(short.values())) != len(short) \
            or any(not s.isalnum() for s in short.values()):
        raise SystemExit("FORMAL88_MODELS and --short must name the same distinct models")
    if any((args.out / name).exists() for name in ("mechanism", "public97", "ext_derivation.json")):
        raise SystemExit(f"Output already holds derived roots: {args.out}")
    report = dict(models=list(models), short_names=short, lines={})
    for line in LINES:
        kit, data = args.source / line / "kit", args.source / line / "data"
        lock = verify_source(kit, data)
        sealed = read_jsonl(kit / MANIFEST)
        jobs = derive_jobs(sealed, models, short)
        new_kit, new_data = args.out / line / "kit", args.out / line / "data"
        shutil.copytree(kit, new_kit)
        shutil.copytree(data, new_data)
        for path in (new_kit, new_data):                 # the source may be mounted read-only; the copies are ours
            for item in [path, *path.rglob("*")]:
                item.chmod(item.stat().st_mode | 0o200)
        dump_jsonl(new_kit / MANIFEST, jobs)
        if line == "public97":
            if sha(kit / "jobs_public97.jsonl") != lock["jobs_sha256"]:
                raise SystemExit("Sealed public97 manifests differ")
            dump_jsonl(new_kit / "jobs_public97.jsonl", jobs)
        new_lock = derive_lock(lock, models, sha(new_kit / MANIFEST), short, sha(data / "data_lock.json"), lock["jobs_sha256"])
        (new_data / "data_lock.json").write_text(json.dumps(new_lock, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        verify_source(new_kit, new_data)
        report["lines"][line] = dict(source_jobs=len(sealed), jobs=len(jobs), first_job=jobs[0]["job_id"],
                                     last_job=jobs[-1]["job_id"], jobs_sha256=sha(new_kit / MANIFEST),
                                     data_lock_sha256=sha(new_data / "data_lock.json"),
                                     targets_sha256=sha(new_kit / "targets88.json"), files=len(new_lock["files"]))
        print(f"{line}: {len(sealed)} sealed jobs -> {len(jobs)} ext jobs ({jobs[0]['job_id']} .. {jobs[-1]['job_id']})")
    (args.out / "ext_derivation.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
