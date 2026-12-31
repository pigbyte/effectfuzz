"""Ext-model access layer (no network, no model call): FORMAL88_MODELS names the manifest's model set in both
modules that read it; OPENAI_ENDPOINT_DROP removes rejected request arguments on the same class-level wrapper as the
endpoint alias and is listed in the model audit; credentials() carries a per-model drop list; the ext builder derives
a full case-major manifest and re-pinned data lock from a sealed one; the session's job-matrix check accepts the
derived manifest only under the ext model set.

  FORMAL88_MODELS=gpt-6.2-sol,claude-sonnet-5-5 python3 -B tests/test_ext_models.py
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT = ("gpt-6.2-sol", "claude-sonnet-5-5")
assert tuple(m for m in os.environ.get("FORMAL88_MODELS", "").split(",") if m) == EXT, "run with FORMAL88_MODELS set"
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import dataset_online as base  # noqa: E402
import expansion_plus38_online as ex  # noqa: E402
import formal88_session as session  # noqa: E402
import formal88_v2_ext_build as ext  # noqa: E402
from openai.resources.chat.completions import Completions  # noqa: E402

results = []


def check(name, ok):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


# 1. model set from the environment in both modules; the default stays the sealed pair
check("FORMAL88_MODELS reaches dataset_online and expansion_plus38_online", base.MODELS == EXT and ex.MODELS == EXT)
code = "import sys; sys.path[:0]=['/wfx','/wfx/experiments']; import dataset_online as b, expansion_plus38_online as e; " \
       "assert b.MODELS == e.MODELS == ('qwen3.7-plus', 'deepseek-v4.1-flash'); print('ok')"
env = {k: v for k, v in os.environ.items() if k != "FORMAL88_MODELS"}
proc = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
check("unset FORMAL88_MODELS keeps the sealed pair", proc.stdout.strip() == "ok")

# 2. endpoint drop on the shared wrapper: rejected argument removed, alias and body kept, audit lists it
calls, seen = [], []
original_create = Completions.create
saved = {k: os.environ.get(k) for k in ("OPENAI_MODEL_ID", "OPENAI_ENDPOINT_BODY", "OPENAI_ENDPOINT_DROP", "OPENAI_BASE_URL")}
try:
    for key in saved:
        os.environ.pop(key, None)

    def fake_create(self, *, model, **kw):
        calls.append((model, kw))
        return "ok"

    Completions.create = fake_create
    base.route_request_timeout()                      # the sealed order: timeout default first, then the alias
    os.environ.update(OPENAI_BASE_URL="http://127.0.0.1:1/v1", OPENAI_MODEL_ID="claude-sonnet-5-5",
                      OPENAI_ENDPOINT_BODY='{"reasoning_effort": "none"}', OPENAI_ENDPOINT_DROP="temperature")
    base.route_model_alias(EXT[1])
    Completions.create(None, model=EXT[1], temperature=0, messages=[], timeout=7)
    Completions.create(None, model=EXT[1], temperature=0, messages=[], extra_body={"top_p": 1})
    Completions.create(None, model="other-model", temperature=0, messages=[])
    audit = base.audit_models(type("P", (), {"name": f"{EXT[1]}/x", "elements": ()})(), "none", EXT[1], {}, {})
    check("drop removes temperature and keeps timeout, body and alias", calls[0] == ("claude-sonnet-5-5", {
        "messages": [], "timeout": 7, "extra_body": {"reasoning_effort": "none"}}))
    check("caller body options win over the endpoint body, drop still applies", calls[1][1]["extra_body"] == {
        "reasoning_effort": "none", "top_p": 1} and "temperature" not in calls[1][1] and calls[1][1]["timeout"] == 240.0)
    check("other models keep their name; the endpoint-level drop applies to every request",
          calls[2][0] == "other-model" and "temperature" not in calls[2][1])
    check("model audit records the drop and its wrapper", audit["endpoint_drop"] == ["temperature"]
          and audit["all_expected_models_match"] is True and audit["endpoint_body"] == {"reasoning_effort": "none"})
    check("wrapper attributes", Completions.create._ef_endpoint_drop == ("temperature",)
          and Completions.create._ef_request_timeout == 240.0
          and Completions.create._ef_endpoint_alias == (EXT[1], "claude-sonnet-5-5", '{"reasoning_effort": "none"}'))
    Completions.create = fake_create
    base.route_request_timeout()
    for key in ("OPENAI_MODEL_ID", "OPENAI_ENDPOINT_BODY"):
        os.environ.pop(key, None)
    os.environ["OPENAI_ENDPOINT_DROP"] = "temperature"
    base.route_model_alias(EXT[1])                       # id equals the internal name, no body: drop alone wraps
    Completions.create(None, model=EXT[1], temperature=0, messages=[])
    check("drop alone installs the wrapper", calls[-1][0] == EXT[1] and "temperature" not in calls[-1][1])
    Completions.create = fake_create
    base.route_request_timeout()
    os.environ.pop("OPENAI_ENDPOINT_DROP")
    base.route_model_alias(EXT[1])
    check("no id, body or drop: nothing is wrapped", getattr(Completions.create, "_ef_endpoint_alias", None) is None)
finally:
    Completions.create = original_create
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

# 3. credentials(): per-model drop list, rejected shapes, default line
line = json.dumps({"a": {"key": "k1", "url": "http://x/v1", "drop": ["temperature"]},
                   "b": {"key": "k2", "url": "http://y/v1", "model": "y-id"}})
creds = session.credentials(line, {"a", "b"}, None)
check("credentials carries drop only when given", creds["a"]["drop"] == ("temperature",) and "drop" not in creds["b"]
      and creds["b"]["model"] == "y-id" and creds["a"]["body"] == {})
for bad in ({"a": {"key": "k", "url": "u", "drop": "temperature"}}, {"a": {"key": "k", "url": "u", "drop": [""]}},
            {"a": {"key": "k", "url": "u", "drop": []}}):
    try:
        session.credentials(json.dumps(bad), {"a"}, None)
        ok = False
    except Exception:
        ok = True
    check(f"credentials rejects drop={bad['a']['drop']!r}", ok)
check("default line has no drop key", "drop" not in session.credentials("one-key", {"a"}, "http://z/v1")["a"])

# 4. builder: case-major manifest for the new models, matrix checks, re-pinned lock
tmp = Path(tempfile.mkdtemp())
try:
    source = tmp / "source"
    sealed_rows, n = [], 0
    for cid in ("ZZ-01-A", "ZZ-01-B"):
        (source / "mechanism/data/cases" / cid).mkdir(parents=True)
        for model, short in (("qwen3.7-plus", "qwen"), ("deepseek-v4.1-flash", "deepseek")):
            for method in ("none", "ef4_scope"):
                n += 1
                sealed_rows.append(dict(case_id=cid, method=method, model=model, job_id=f"{cid}__{short}__{method}",
                                        seq=n, suite="banking", dataset="D2", backend="banking_native", track="X", wave=1))
    kit, data = source / "mechanism/kit", source / "mechanism/data"
    kit.mkdir(parents=True)
    (data / "graphs").mkdir(parents=True)
    ext.dump_jsonl(kit / "jobs1056.jsonl", sealed_rows)
    (kit / "targets88.json").write_text("{}\n")
    (data / "cases88.jsonl").write_text("{}\n")
    (data / "graphs/g.json").write_text("{}\n")
    lock = dict(run_commit="c" * 40, method="rule_plus/formal88_v2_96", models=["qwen3.7-plus", "deepseek-v4.1-flash"],
                cells=2, targets_sha256=ext.sha(kit / "targets88.json"), jobs_sha256=ext.sha(kit / "jobs1056.jsonl"),
                files={p.relative_to(data).as_posix(): ext.sha(p) for p in sorted(data.rglob("*")) if p.is_file()},
                graphs={"banking_native": {"sha256": ext.sha(data / "graphs/g.json")}})
    (data / "data_lock.json").write_text(json.dumps(lock, indent=1) + "\n")
    shutil.copytree(source / "mechanism", source / "public97")
    (source / "public97/kit/public97.json").write_text("{}\n")
    shutil.copy(kit / "jobs1056.jsonl", source / "public97/kit/jobs_public97.jsonl")
    plock = json.loads((source / "public97/data/data_lock.json").read_text())
    plock.update(method="rule_plus/public97", public97_sha256=ext.sha(source / "public97/kit/public97.json"))
    (source / "public97/data/data_lock.json").write_text(json.dumps(plock, indent=1) + "\n")

    derived = ext.derive_jobs(sealed_rows, EXT, {"gpt-6.2-sol": "gpt", "claude-sonnet-5-5": "claude"})
    check("derived manifest is case-major, model then method, seq 1..8",
          [(j["seq"], j["job_id"]) for j in derived] == [
              (1, "ZZ-01-A__gpt__none"), (2, "ZZ-01-A__gpt__ef4_scope"), (3, "ZZ-01-A__claude__none"), (4, "ZZ-01-A__claude__ef4_scope"),
              (5, "ZZ-01-B__gpt__none"), (6, "ZZ-01-B__gpt__ef4_scope"), (7, "ZZ-01-B__claude__none"), (8, "ZZ-01-B__claude__ef4_scope")])
    check("derived rows keep every sealed field except seq / model / job_id",
          all({k: v for k, v in a.items() if k not in ("seq", "model", "job_id")} ==
              {k: v for k, v in b.items() if k not in ("seq", "model", "job_id")}
              for a, b in zip(derived[:2] + derived[4:6], [sealed_rows[0], sealed_rows[1], sealed_rows[4], sealed_rows[5]])))
    try:
        ext.derive_jobs(sealed_rows[:-1], EXT, {"gpt-6.2-sol": "gpt", "claude-sonnet-5-5": "claude"})
        ok = False
    except SystemExit:
        ok = True
    check("builder rejects an incomplete sealed matrix", ok)
    new_lock = ext.derive_lock(lock, EXT, "f" * 64, {"gpt-6.2-sol": "gpt", "claude-sonnet-5-5": "claude"}, "a" * 64, "b" * 64)
    check("derived lock changes only models / jobs_sha256 and records its source",
          new_lock["models"] == list(EXT) and new_lock["jobs_sha256"] == "f" * 64
          and new_lock["ext_models"]["source_lock_sha256"] == "a" * 64 and new_lock["ext_models"]["source_models"] == lock["models"]
          and {k: v for k, v in new_lock.items() if k not in ("models", "jobs_sha256", "ext_models")}
          == {k: v for k, v in lock.items() if k not in ("models", "jobs_sha256")})
    check("source verification passes and detects a changed file", ext.verify_source(kit, data)["cells"] == 2)
    (data / "cases88.jsonl").write_text("changed\n")
    try:
        ext.verify_source(kit, data)
        ok = False
    except SystemExit:
        ok = True
    check("source verification rejects a changed data file", ok)
    (data / "cases88.jsonl").write_text("{}\n")
    out = tmp / "derived"
    proc = subprocess.run([sys.executable, "-B", str(ROOT / "experiments/formal88_v2_ext_build.py"), "--source", str(source),
                           "--out", str(out), "--short", "gpt-6.2-sol=gpt,claude-sonnet-5-5=claude"],
                          env=dict(os.environ), capture_output=True, text=True)
    report = json.loads((out / "ext_derivation.json").read_text()) if proc.returncode == 0 else {}
    check("end-to-end derivation writes both lines with verified copies",
          proc.returncode == 0 and report["lines"]["mechanism"]["jobs"] == 8 and report["lines"]["public97"]["jobs"] == 8
          and ext.sha(out / "public97/kit/jobs_public97.jsonl") == report["lines"]["public97"]["jobs_sha256"]
          and json.loads((out / "mechanism/data/data_lock.json").read_text())["models"] == list(EXT))

    # 5. the session's job-matrix check accepts the derived manifest under the ext model set only (synthetic case ids
    #    are outside every split registry, so the split resolver is replaced for this check only)
    cases = {cid: dict(case_id=cid, suite="banking", dataset="D2", backend="banking_native", track="X", evaluation_split="untouched_holdout")
             for cid in ("ZZ-01-A", "ZZ-01-B")}
    for row in derived:
        row["evaluation_split"] = "untouched_holdout"
    methods = ("none", "ef4_scope")
    saved_resolver = session.resolve_split
    session.resolve_split = lambda row: row["evaluation_split"]
    try:
        check("check_jobs accepts the derived manifest under FORMAL88_MODELS",
              set(session.check_jobs(derived, cases, set(cases), methods)) == {j["job_id"] for j in derived})
        saved_models = ex.MODELS
        ex.MODELS = ("qwen3.7-plus", "deepseek-v4.1-flash")
        try:
            session.check_jobs(derived, cases, set(cases), methods)
            ok = False
        except Exception:
            ok = True
        check("check_jobs rejects it under the sealed model set", ok)
        ex.MODELS = saved_models
    finally:
        session.resolve_split = saved_resolver
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
