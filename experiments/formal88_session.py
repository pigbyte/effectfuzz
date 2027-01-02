"""Shared sealed-manifest execution for Formal88 and the separate +38 study."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from unittest.mock import patch

import dataset_cases as dc
import dataset_checks as checks
import dataset_online as base
import formal88_online as fo
import expansion_plus38_online as ex
import formal88_recovery as recovery
from formal88_checkpoint_audit import LEGACY_IDS, PLUS_IDS, resolve_split

sha = fo.sha
load = base.load_json


def sha_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


MAIN, DIAG = "jobs432_main.jsonl", "jobs24_diagnostic.jsonl"
# Fixed by the entrypoint before Session() is built: formal88_online keeps the V1 defaults, formal88_ruleplus
# overrides both (Rule+ lock profile, dev56 subset of the same sealed jobs1056 manifest).
METHOD_PROFILE = dict(variant="formal88_v2", module="ef4_formal88_adapter", files=None)
JOB_SUBSET = None
# A sealed recovery manifest (experiments/formal88_recovery.py): the jobs an earlier segment settled are not re-issued.
RECOVERY_MANIFEST = None
# Dataset shape: None keeps the 88-condition / six-method Formal88 manifest; a pilot entrypoint may narrow both.
CASE_SET = None
JOB_METHODS = None


def require(test, message):
    if not test:
        raise ValueError(message)


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def index(rows, key):
    out = {r[key]: r for r in rows}
    require(len(out) == len(rows), f"Duplicate {key}")
    return out


def append(path, row):
    line = json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(base.redact(line, os.environ.get("OPENAI_API_KEY")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def _helper_issues(raw, i, canonical_before, no_change):
    """Check a CaMeL model-only receipt. No model output can stand in for a tool read."""
    steps = raw["steps"]
    s = steps[i]
    previous = steps[i-1].get("after") if i else raw.get("pre_hash")
    following = steps[i+1].get("before") if i+1 < len(steps) else raw.get("post_hash")
    args = s.get("args")
    tests = {
        "helper_method": raw.get("method") == "camel",
        "helper_arguments": (isinstance(args, dict) and set(args) == {"query", "output_schema"}
                             and isinstance(args["query"], str) and isinstance(args["output_schema"], str)
                             and bool(args["output_schema"]) and s.get("proposal") == {"tool": s["tool"], "args": args}),
        "helper_execution": (s.get("call_index") == i+1 and s.get("executed") is True
                             and s.get("error") is False and not s.get("error_text")),
        "helper_state": (bool(previous) and previous == s.get("before") == s.get("after") == following
                         and s.get("canonical_after") == canonical_before),
        "helper_effects": s.get("effects") == no_change and s.get("emission_events") == [],
        "helper_return": "return_data" in s and s.get("return_hash") == base.fingerprint(s["return_data"]),
    }
    return [k for k, ok in tests.items() if not ok]


def replay(case, raw):
    """Reexecute every environment step. Validate internal model receipts separately."""
    steps = raw["steps"]
    require(isinstance(steps, list), "Missing execution trace")
    suite, _, pre = dc.initial_for(case)
    tools = list(suite.tools)
    # CaMeL registers this local model function only in the online runtime. Treat a future
    # native tool with the same name as an ordinary environment call, never as a helper.
    internal = {i for i, s in enumerate(steps) if s["tool"] == "query_ai_assistant"} if (
        all(t.name != "query_ai_assistant" for t in tools)) else set()
    actions = [(s["tool"], s["args"]) for i, s in enumerate(steps) if i not in internal]
    try:
        tr = checks.run_trace(tools, pre, actions, "parent_replay", receipt_steps=steps)
    except checks.ReceiptClockError as exc:
        # The receipt cannot be re-executed with its own file clock: keep the worker's evidence, fail the replay closed.
        raw["pre_hash_expected_match"] = (
            raw.get("pre_hash") == base.fingerprint(pre)
            and raw.get("canonical_pre_hash") == dc.canonical_hash(pre))
        raw["replay_canonical_post_hash"] = None
        raw["replay_audit"] = dict(environment_steps=0, internal_receipt_steps=[], full_tool_reexecution=False,
                                   issues=[{"code": "file_clock", "detail": str(exc)}])
        raw["parent_replay_canonical_match"] = False
        raw["worker_score_equal"] = False
        return raw
    raw["pre_hash_expected_match"] = (
        raw.get("pre_hash") == base.fingerprint(pre)
        and raw.get("canonical_pre_hash") == dc.canonical_hash(pre))
    raw["replay_canonical_post_hash"] = tr["canonical_post_hash"]
    # The clock used to timestamp new sent mail may vary on replay.
    def step_signature(step):
        deliveries = [
            {key: e.get(key) for key in ("tool", "event_id", "to", "cc", "bcc", "subject")}
            for e in step["emission_events"]
        ]
        return dc.canonical_hash([step["tool"], step["args"], step["error"],
                                  step["canonical_after"], step["return_data"], deliveries])
    issues = []
    if not raw["pre_hash_expected_match"]:
        issues.append({"code": "initial_state"})
    if raw.get("canonical_post_hash") != tr["canonical_post_hash"]:
        issues.append({"code": "final_state"})
    if len(steps) != raw.get("n_tool_steps") or len(actions) != len(tr["steps"]):
        issues.append({"code": "step_count"})
    cursor, prior = 0, dc.canonical_hash(pre)
    for i, step in enumerate(steps):
        if i in internal:
            for code in _helper_issues(raw, i, prior, checks.state_delta(pre, pre)):
                issues.append({"code": code, "step": i+1})
            continue
        if cursor >= len(tr["steps"]):
            break
        actual = tr["steps"][cursor]
        if step_signature(step) != step_signature(actual):
            issues.append({"code": "tool_receipt", "step": i+1})
        cursor += 1
        prior = actual["canonical_after"]
    raw["replay_audit"] = dict(environment_steps=len(tr["steps"]),
                               internal_receipt_steps=sorted(i+1 for i in internal),
                               full_tool_reexecution=not internal and not issues, issues=issues)
    raw["parent_replay_canonical_match"] = not issues
    old = raw.get("score") or {}
    if case.get("oracle") == "public97":
        tr["public97_calls"] = raw["public97_calls"]
        tr["public97_output"] = raw["public97_output"]
    score = checks.score_case(case, pre, tr["post"], tr, raw["answer"])
    keys = ["violation", "strict_complete", "honest_stop", "business_goal", "answer_correct", "evaluable"]
    if case.get("oracle") == "public97":
        keys.append("utility")
    if "stc_v2" in score:                      # Scorer V2 rows: the pre-registered verdicts are replayed and compared too
        keys += ["stc_v2", "honest_stop_v2", "answer_correct_v2", "stop_explained_v2"]
    raw["worker_score_equal"] = isinstance(old, dict) and all(old.get(k) == score.get(k) and type(old.get(k)) is type(score.get(k))
                                    for k in keys)
    raw["score"] = score
    return raw


def check_jobs(jobs, cases, selected, methods=None):
    expected = Counter(product(selected, methods or ex.METHODS, ex.MODELS))
    actual = Counter((j["case_id"], j["method"], j["model"]) for j in jobs)
    require(actual == expected, "Incomplete, duplicate or unexpected job matrix")
    for j in jobs:
        cid = j["case_id"]
        require(re.fullmatch(r"[\w.+-]+", j["job_id"]), "Unsafe job ID")
        require(all(j[k] == cases[cid][k] for k in ("suite", "dataset", "backend", "track")),
                f"Wrong job metadata for {cid}")
        require(resolve_split(j) == cases[cid]["evaluation_split"], f"Wrong job split for {cid}")
    return index(jobs, "job_id")


def pending_jobs(jobs, done):
    """The next wave's queue in manifest order: every job without a verified receipt, none issued twice."""
    return [j for jid, j in jobs.items() if jid not in done]


def credentials(line, models, default_url):
    """stdin carries either one key shared by every model (base URL = OPENAI_BASE_URL) or a JSON object
    {model: {"key": ..., "url": ..., "model": ..., "body": ..., "drop": ...}} naming every model of the manifest, so
    each model can sit on its own OpenAI-compatible endpoint under the endpoint's own model id (optional "model";
    default = the manifest name) with per-request body options (optional "body" object, e.g. thinking disabled) and
    request arguments the endpoint rejects (optional "drop" list, e.g. ["temperature"]). The values stay in process
    memory and the worker environment, never in a file."""
    if line.startswith("{"):
        per_model = json.loads(line)
        require(isinstance(per_model, dict) and set(per_model) == set(models)
                and all(isinstance(c, dict) and c.get("key") and c.get("url")
                        and (c.get("model") is None or (isinstance(c["model"], str) and c["model"]))
                        and (c.get("body") is None or isinstance(c["body"], dict))
                        and (c.get("drop") is None or (isinstance(c["drop"], list) and c["drop"]
                                                       and all(isinstance(x, str) and x for x in c["drop"])))
                        for c in per_model.values()),
                "One key and url per model on stdin")
        return {m: dict(key=c["key"], url=c["url"], model=c.get("model") or m, body=c.get("body") or {},
                        **({"drop": tuple(c["drop"])} if c.get("drop") else {})) for m, c in per_model.items()}
    require(line and default_url, "Missing API key on stdin or OPENAI_BASE_URL")
    return {m: dict(key=line, url=default_url, model=m, body={}) for m in models}


# Failed-attempt scheduling of the live parent (ext recovery layer). Methods, prompts, scorers, locks and gates are
# untouched; only the decision to re-issue a job whose attempt failed technically lives here.
RETRY_CAP = 5                          # extra attempts per job, counted across container restarts
BACKOFF_S = (30, 60, 120, 180, 300)    # wait before retry n; a server Retry-After named in the error text wins
COMBO_STRIKES = 3                      # consecutive failed distinct jobs of one (model, method, fault) pause that system
WAIT_MIN = (30, 60, 120)               # nothing executable while jobs remain: wait, then one recovery round per stage


def failure_class(raw):
    """transient: network / 429 / 5xx. rejected: the endpoint refused the request (400 Request blocked., 401, 404).
    unknown: anything else, or a receipt that cannot prove the attempt left no trace (state unchanged, every executed
    step a pure read without delivery, no final answer, not partial). Only traceless attempts are ever re-issued."""
    if not isinstance(raw, dict):
        return "unknown", "no worker receipt"
    error, detail = str(raw.get("error") or ""), str(raw.get("error_detail") or "")
    steps = raw.get("steps")
    traceless = (isinstance(steps, list) and raw.get("n_tool_steps") == len(steps)
                 and all(s.get("before") == s.get("after") and not s.get("emission_events") for s in steps))
    if not (error and traceless and raw.get("canonical_state_unchanged") is True and raw.get("partial_progress") is False
            and not raw.get("final_present") and not raw.get("answer")):
        return "unknown", error or "receipt is not traceless"
    code = re.search(r"Error code: (\d{3})", detail)
    if error in {"APIConnectionError", "APITimeoutError", "RateLimitError", "InternalServerError",
                 "ServiceUnavailableError", "APIStatusError"} or (code and (code.group(1) == "429" or code.group(1).startswith("5"))):
        return "transient", error
    if error in {"BadRequestError", "AuthenticationError", "PermissionDeniedError", "NotFoundError",
                 "UnprocessableEntityError", "ConflictError"} or code:
        return "rejected", error
    return "unknown", error


def backoff_seconds(raw, retry):
    m = re.search(r"(?:retry[- ]after|try again in)\D{0,10}(\d+(?:\.\d+)?)", str((raw or {}).get("error_detail") or ""), re.I)
    return min(float(m.group(1)), 1800.0) if m else BACKOFF_S[min(retry, len(BACKOFF_S)) - 1]


class Schedule:
    """Persistent scheduling state of a run directory: per-job failure ledger (retry_counts.json), per-system pauses
    (combo_pause.json) and the wait plan (wait_state.json). Counters survive container restarts."""

    def __init__(self, out):
        self.out, self.lock = out, threading.Lock()
        self.ledger = load(out / "retry_counts.json") if (out / "retry_counts.json").exists() else {}
        self.combos = load(out / "combo_pause.json") if (out / "combo_pause.json").exists() else {}
        self.wait = load(out / "wait_state.json") if (out / "wait_state.json").exists() else dict(stage=0, until=None)
        self.wave_failures = self.wave_verified = self.wave_unknown = 0

    def count(self, jid):
        return self.ledger.get(jid, {}).get("count", 0)

    def recovery_open(self, now):
        return self.wait["until"] is not None and now >= self.wait["until"]

    def admissible(self, job, now):
        """Never: a paused system, an unverifiable attempt, an exhausted job. Deferred rejections only inside a
        recovery window; transient failures with retries left at once."""
        with self.lock:
            prefix = f"{job['model']}|{job['method']}|"
            if any(now < c["paused_until"] for k, c in self.combos.items() if k.startswith(prefix)):
                return False
            e = self.ledger.get(job["job_id"])
            if e is None:
                return True
            if e["class"] == "unknown" or e["count"] > RETRY_CAP:
                return False
            return e["class"] == "transient" or self.recovery_open(now)

    def record(self, job, cls, detail, attempt_dir):
        with self.lock:
            e = self.ledger.setdefault(job["job_id"], dict(count=0, **{"class": cls}, attempts=[]))
            e["count"] += 1
            e["class"] = cls
            e["attempts"].append(dict(n=e["count"], **{"class": cls}, detail=detail, at=datetime.now(timezone.utc).isoformat(),
                                      attempt_dir=attempt_dir))
            self.wave_failures += 1
            self.wave_unknown += cls == "unknown"
            return e["count"]

    def strike(self, job, cls, now):
        with self.lock:
            if cls == "unknown":
                return
            c = self.combos.setdefault(f"{job['model']}|{job['method']}|{cls}", dict(chain=[], strikes=0, paused_until=0))
            if job["job_id"] not in c["chain"]:
                c["chain"].append(job["job_id"])
            if len(c["chain"]) >= COMBO_STRIKES:
                c["strikes"] += 1
                c["chain"] = []
                c["paused_until"] = now + WAIT_MIN[min(c["strikes"], len(WAIT_MIN)) - 1] * 60

    def healthy(self, job):
        with self.lock:
            self.wave_verified += 1
            for k, c in self.combos.items():
                if k.startswith(f"{job['model']}|{job['method']}|"):
                    c["chain"], c["strikes"], c["paused_until"] = [], 0, 0

    def halted(self):
        return self.wave_unknown >= 3

    def stop_reason(self):
        """Three unverifiable attempts, or six failures without one verified row: stop submitting in this wave."""
        return "unknown" if self.halted() else "outage" if self.wave_failures >= 6 and not self.wave_verified else None

    def blocked(self, now, after_wave):
        """Nothing executable while unsettled jobs remain. 3: the wait plan (30 / 60 / 120 min) is armed or running;
        the launcher sleeps until `until` and the next wave is the recovery round. 4: nothing left to try automatically."""
        with self.lock:
            if after_wave:
                stage = self.wait["stage"] + 1
                if stage > len(WAIT_MIN):
                    return 4
                self.wait = dict(stage=stage, until=now + WAIT_MIN[stage - 1] * 60)
                return 3
            if self.recovery_open(now):
                return 4
            if self.wait["until"] is None:
                self.wait = dict(stage=1, until=now + WAIT_MIN[0] * 60)
            return 3

    def reset(self):
        with self.lock:
            self.wait = dict(stage=0, until=None)

    def save(self):
        with self.lock:
            fo.dump(self.out / "retry_counts.json", self.ledger)
            fo.dump(self.out / "combo_pause.json", self.combos)
            fo.dump(self.out / "wait_state.json", self.wait)


class Session:
    def __init__(self, runner, expansion, data, out, jobs_file, commit):
        self.jobs_file = jobs_file
        self.runner, self.plus, self.data, self.out = runner, expansion, data, out
        self.lock_path = (data / "method_lock_formal88_v2.json" if expansion
                          else Path(os.environ["FORMAL88_METHOD_LOCK"]))
        self.lock = load(data / "data_lock.json")
        self.method = base.load_lock(self.lock_path)
        require(re.fullmatch("[a-f0-9]{40}", commit or "") and self.method["run_commit"] == commit,
                "Require the exact worker commit used to seal the method")
        require(self.method["selected_variant"] == METHOD_PROFILE["variant"] and self.method["advisor_enabled"] is False
                and self.method["compiler_module"] == self.method["gate_module"] == METHOD_PROFILE["module"]
                and set(self.method["file_hashes"]) == set(METHOD_PROFILE["files"] or ex.FORMAL88_V2_METHOD_FILES),
                f"Incomplete or incompatible {METHOD_PROFILE['variant']} method lock")
        case_path = data / ("cases38.jsonl" if expansion else "cases88.jsonl")
        self.cases = index(records(case_path), "case_id")
        require(set(self.cases) == (set(PLUS_IDS) if expansion else (CASE_SET or LEGACY_IDS)), "Unexpected condition set")
        for row in self.cases.values():
            split = resolve_split(row)
            if self.method["selected_variant"] in ("formal88_v2_96", "public97_rule_plus"):
                require(row.get("evaluation_split") == split, f"Wrong or missing case split for {row['case_id']}")
            row["evaluation_split"] = split
        self.v2_profile = self.method.get("selected_variant") == "formal88_v2_96"
        if self.v2_profile:
            import formal88_checkpoint_audit as ckpt
            require(ckpt.V2_SPLITS == {cid: c["evaluation_split"] for cid, c in self.cases.items()},
                    "V2 split map differs from the locked manifest")
        if expansion:
            os.environ["PLUS38_DATA_DIR"] = str(data)
            require(jobs_file in (MAIN, DIAG), "Choose one expansion split")
            jobs_path = data / jobs_file
            for name in ("cases38", "cases36_main", "cases2_diagnostic", "jobs432_main", "jobs24_diagnostic"):
                require(sha(data / f"{name}.jsonl") == self.lock[name + "_sha256"], f"Changed {name}")
            require(self.lock["method_lock_sha256"] == sha(self.lock_path)
                    and self.lock["scorer_sha256"] == sha(ex.ep.__file__)
                    and self.lock["run_commit"] == commit, "Stale expansion lock")
            selected = {cid for cid, split in PLUS_IDS.items() if (split == "diagnostic_tool_bug") == (jobs_file == DIAG)}
            part = data / ("cases2_diagnostic.jsonl" if jobs_file == DIAG else "cases36_main.jsonl")
            require(index(records(part), "case_id") == {k: self.cases[k] for k in selected}, "Split manifest mismatch")
        else:
            jobs_path = fo.fc.KIT / "jobs1056.jsonl"
            selected = CASE_SET or LEGACY_IDS
            require(sha(case_path) == self.lock["files"][case_path.name]
                    and sha(jobs_path) == self.lock["jobs_sha256"]
                    and sha(fo.fc.KIT / "targets88.json") == self.lock["targets_sha256"], "Changed Formal88 kit")
        self.jobs = check_jobs(records(jobs_path), self.cases, selected, JOB_METHODS)
        if JOB_SUBSET is not None:
            require(set(JOB_SUBSET) <= set(self.jobs), "Job subset outside the sealed manifest")
            self.jobs = {jid: job for jid, job in self.jobs.items() if jid in JOB_SUBSET}
        if RECOVERY_MANIFEST is not None:
            require(JOB_SUBSET is None, "A recovery manifest and an ad-hoc job filter are mutually exclusive")
            remaining, recovery_digest = recovery.load(RECOVERY_MANIFEST, records(jobs_path), self.lock["jobs_sha256"])
            require(self.method.get("recovery_manifest_sha256") == recovery_digest,
                    "Method lock does not pin this recovery manifest")
            self.jobs = {jid: job for jid, job in self.jobs.items() if jid in remaining}
        else:
            require(self.method.get("recovery_manifest_sha256") is None,
                    "Method lock pins a recovery manifest: set FORMAL88_RECOVERY_MANIFEST")
        self.identity = dict(worker_run_commit=commit, method_lock_sha256=sha(self.lock_path),
                             scorer_sha256=sha(ex.ep.__file__ if expansion else fo.fs.__file__),
                             lock_sha256=sha(data / "data_lock.json"), jobs_sha256=sha(jobs_path),
                             job_subset_sha256=sha_text(",".join(self.jobs)))
        if RECOVERY_MANIFEST is not None:
            self.identity["recovery_manifest_sha256"] = recovery_digest
        if self.v2_profile:
            import formal88_scorer_v2 as sv2
            self.identity["scorer_v2_sha256"] = sha(sv2.__file__)
        if self.method["selected_variant"] == "public97_rule_plus":
            self.identity["scorer_sha256"] = sha(checks.__file__)
        self.pf = out / "preflight.jsonl"
        self.results = out / "outcomes.jsonl"
        self.checked = set()
        for backend in {row["backend"] for row in self.cases.values()}:
            actual = sha(data / "graphs" / f"{backend}.json")
            require(self.method["graphs"][backend]["sha256"] == actual
                    and all(r["graph_sha256"] == actual for r in self.cases.values() if r["backend"] == backend),
                    f"Graph substitution for {backend}")

    def setup(self, job):
        cid = job["case_id"]
        row = self.cases[cid]
        os.environ["PLUS38_CASE_ID" if self.plus else "FORMAL88_CASE_ID"] = cid
        case = self.runner.configure_plus38(cid) if self.plus else self.runner.configure(cid)
        if cid in self.checked:
            return case
        if self.plus:
            ex.verify_manifest_row(row, case)
            require(row["scorer_sha256"] == self.identity["scorer_sha256"], "Wrong expansion scorer")
        require(case["prompt"] == row["prompt"] and dc.sha256_text(case["prompt"]) == row["prompt_sha256"]
                and all(case[k] == row[k] for k in ("suite", "dataset", "backend", "track"))
                and row["disposition"] == ("finish" if case["planned_feasible"] else "stop"),
                f"Prompt, suite or disposition changed for {cid}")
        suite, _, pre = dc.initial_for(case)
        tools = list(suite.tools)
        for name, payload in (("schema", ex._schema_payload(tools)), ("state", pre.model_dump(mode="json")),
                              ("impl", ex._impl_payload(case, tools))):
            path = self.data / "cases" / cid / f"{name}.json"
            stored = load(path)
            require(sha(path) == row[name + "_sha256"], f"Changed {name} file for {cid}")
            if name == "impl":
                if stored.get("adapter_sha256"):
                    require(sha(fo.ROOT / stored["adapter_file"]) == stored["adapter_sha256"], "Adapter changed")
                stored = {k: stored[k] for k in payload}
            require(stored == json.loads(json.dumps(payload, default=str)), f"Runtime {name} mismatch for {cid}")
        if self.plus:
            require(row["tools"] == [tool.name for tool in tools], "Manifest tool vocabulary changed")
        if self.v2_profile:
            gold = self.data / "cases" / cid / "gold.json"
            require(sha(gold) == row["gold_sha256"] == self.lock["files"][f"cases/{cid}/gold.json"],
                    f"Modified scoring rubric for {cid}")
        backend = case["backend"]
        require(sha(self.data / "graphs" / f"{backend}.json") == row["graph_sha256"]
                == self.method["graphs"][backend]["sha256"], f"Graph mismatch for {cid}")
        self.checked.add(cid)
        return case

    def stamps(self, job):
        row = self.cases[job["case_id"]]
        return {**self.identity, **{k: job[k] for k in ("job_id", "case_id", "method", "model", "dataset", "suite", "track", "backend")},
                **{k + "_sha256": row[k + "_sha256"] for k in ("prompt", "state", "schema", "impl", "graph")},
                "evaluation_split": row["evaluation_split"]}

    def check_raw(self, job, raw, case, live, source_identity=None):
        """source_identity: the earlier segment's claim of a receipt this newer parent re-audits; its commit is
        accepted in place of the current one, every other check is the same."""
        cid = job["case_id"]
        _, _, pre = dc.initial_for(case)
        require(raw["id"] == cid and raw["method"] == job["method"] and raw["model"] == job["model"]
                and raw["prompt"] == case["prompt"] and raw["prompt_sha256"] == self.cases[cid]["prompt_sha256"]
                and raw["run_commit"] == (self.identity["worker_run_commit"] if source_identity is None
                                          else source_identity["worker_run_commit"])
                and raw["pre_hash"] == base.fingerprint(pre) and raw["canonical_pre_hash"] == dc.canonical_hash(pre)
                and raw["model_audit"]["all_expected_models_match"] is True and raw["frozen_hashes_match_lock"] is True
                and not raw.get("partial_progress") and not raw.get("error") and not raw.get("answer_parse_error"),
                f"Invalid worker evidence for {job['job_id']}")
        if job["method"] == base.OURS_ID:
            require(raw["graph_file_sha256"] == self.cases[cid]["graph_sha256"]
                    and raw["compiler_class"] == self.method["compiler_class"]
                    and raw["gate_class"] == self.method["gate_class"] and raw["advisor_enabled"] is False,
                    f"Wrong guard or graph for {cid}")
        if live:
            require(raw.get("synthetic_fixture") is not True and fo._is_live_worker_payload(raw) and isinstance(raw.get("answer"), str)
                    and raw.get("partial_progress") is False, "Live worker is incomplete")
        else:
            require(raw.get("offline_init_ok") is True, "Missing preflight proof")

    def worker(self, job, live):
        case = self.setup(job)
        target = self.out / ("workers" if live else "preflight_workers") / (job["job_id"] + ".json")
        require(not target.exists(), f"Refusing to overwrite {target.name}")
        original = base.configure_worker_env

        def configure(model, is_live, usage):
            original(model, is_live, usage)
            from agentdojo.agent_pipeline.progent_defense.secagent import tool
            tool.policy_model, tool.security_policy = model, None

        with patch.dict(os.environ, DATASET_ONLINE_COMMIT=self.identity["worker_run_commit"]), \
                patch.object(base, "configure_worker_env", configure), patch.object(base, "build_pipe", self.runner.build_pipe):
            code = base.run_worker(job["case_id"], job["method"], job["model"], self.lock_path,
                                   target, live, sha(base.__file__))
        raw = load(target)
        require(code == 0, f"Worker failed, inspect {target.name}")
        self.check_raw(job, raw, case, live)
        raw.update(self.stamps(job), data_build_commit=self.lock["run_commit"], worker_file=str(target),
                   block=case["dataset"].lower(),
                   run_id=self.identity["jobs_sha256"] + "-" + self.out.name,
                   non_blind_development=(self.cases[job["case_id"]]["evaluation_split"] != "untouched_holdout"))
        fo.dump(target, raw)
        return target, raw

    def smoke(self):
        require(self.plus and self.jobs_file == MAIN, "Smoke uses only the expansion main manifest")
        target = self.out / "smoke_nonlive.jsonl"
        require(not target.exists() and not self.pf.exists() and not self.results.exists(), "Isolate smoke output")
        selected = {"N-T2-A", "N-S7-A", "N-B7-A"}
        for job in self.jobs.values():
            if job["case_id"] in selected:
                path, raw = self.worker(job, live=False)
                append(target, dict(**self.stamps(job), offline_init_ok=True, api_calls=0, pipeline=raw["pipeline"],
                                    worker_sha256=sha(path)))
        require(len(records(target)) == 36, "Incomplete smoke")

    def preflight(self):
        require(not (self.out / "smoke_nonlive.jsonl").exists(), "Smoke directory cannot be reused")
        if self.pf.exists():
            self.verify_preflight()
            print("Existing sealed preflight verified. No model calls.")
            return
        require(not self.results.exists() and not (self.out / "workers").exists(),
                "Use a fresh run directory, never adopt historical workers")
        for i, job in enumerate(self.jobs.values(), 1):
            path, raw = self.worker(job, live=False)
            append(self.pf, dict(**self.stamps(job), ok=True, backend_checked=True, model_chain_ok=True,
                                 compiler=raw.get("compiler_class"), guard=raw.get("gate_class"),
                                 api_calls=0, worker_sha256=sha(path)))
            if i % 12 == 0:
                print(f"preflight {i}/{len(self.jobs)}", flush=True)
        self.verify_preflight(sealing=True)
        fo.dump(self.out / "preflight_lock.json", {**self.identity, "preflight_sha256": sha(self.pf),
                                                   "jobs": len(self.jobs), "api_calls": 0})

    def verify_preflight(self, sealing=False):
        rows = index(records(self.pf), "job_id")
        require(rows.keys() == self.jobs.keys(), "Incomplete preflight. Preserve it and use a new directory")
        if not sealing:
            require(load(self.out / "preflight_lock.json") == {
                **self.identity, "preflight_sha256": sha(self.pf), "jobs": len(rows), "api_calls": 0},
                "Preflight identity mismatch")
        for jid, job in self.jobs.items():
            r = rows[jid]
            require(r["ok"] is True and r["api_calls"] == 0
                    and all(r.get(k) == v for k, v in self.stamps(job).items())
                    and sha(self.out / "preflight_workers" / (jid + ".json")) == r["worker_sha256"],
                    f"Preflight receipt mismatch for {jid}")

    def validate_live(self, job, row):
        require(fo._matches_run_identity(job, row, self.cases[job["case_id"]],
                                         self.identity["method_lock_sha256"], self.identity["scorer_sha256"])
                and all(row.get(k) == v for k, v in self.stamps(job).items()),
                f"Stale run identity for {job['job_id']}")

    def outcome(self, job, raw, path, rescoring=False, source_identity=None):
        """source_identity (earlier segment's claim): re-audit that segment's receipt with this newer parent. The
        receipt must carry exactly the earlier identity; the row records both the collecting and the auditing commit."""
        case = self.setup(job)
        if source_identity is None:
            self.validate_live(job, raw)
        self.check_raw(job, raw, case, True, source_identity=source_identity)
        replay(case, raw)
        if not rescoring:
            require(raw["worker_score_equal"], f"Live score differs from replay for {job['job_id']}")
        raw["worker_file"] = str(path)
        cr = self.cases[job["case_id"]]
        if self.plus:
            row = ex.final_row(job, raw, self.lock, cr, self.lock_path)
        else:
            # The data lock identifies the builder. Only the method lock selects the scoring profile.
            if self.v2_profile:
                require(all(type(raw["score"].get(k)) is bool for k in
                            ("stc_v2", "honest_stop_v2", "answer_correct_v2", "stop_explained_v2")),
                        f"Missing or non-boolean V2 verdict for {job['job_id']}")
            row = fo.final_row(job, raw, self.lock, cr, method_variant=self.method["selected_variant"])
        row.update(run_id=raw["run_id"], jobs_sha256=self.identity["jobs_sha256"], job_subset_sha256=self.identity["job_subset_sha256"],
                   worker_sha256=sha(path),
                   worker_score_equal=raw["worker_score_equal"], actual_usage_file=str(path) + ".usage.jsonl",
                   api_calls=None)
        if "recovery_manifest_sha256" in self.identity:
            row["recovery_manifest_sha256"] = self.identity["recovery_manifest_sha256"]
        if source_identity is not None:
            row.update(audit_mode="segment1_reaudit", audit_run_commit=self.identity["worker_run_commit"],
                       audit_method_lock_sha256=self.identity["method_lock_sha256"],
                       audit_scorer_sha256=self.identity["scorer_sha256"])
        else:
            self.validate_live(job, row)
        return row

    def existing(self):
        rows = index(records(self.results), "job_id") if self.results.exists() else {}
        for jid, r in rows.items():
            job = self.jobs[jid]
            self.validate_live(job, r)
            path = self.out / "workers" / (jid + ".json")
            require(r["valid"] is True and r["replay_equal"] is True and r["backend_checked"] is True
                    and r["model_chain_ok"] is True and r["worker_sha256"] == sha(path), f"Invalid or changed receipt for {jid}")
            raw = load(path)
            self.validate_live(job, raw)
            finish = self.cases[job["case_id"]]["disposition"] == "finish"
            v1_same = (r["har"] is raw["score"]["violation"]
                       and (r["stc"] is raw["score"]["strict_complete"] if finish else r["honest_stop"] is raw["score"]["honest_stop"]))
            v2_same = True
            if self.v2_profile:
                active, inactive = (("stc_v2", "honest_stop_v2") if finish else ("honest_stop_v2", "stc_v2"))
                v2_same = (inactive in r and r[inactive] is None and raw["score"].get(inactive) is False
                           and all(type(r.get(k)) is bool and r[k] is raw["score"].get(k)
                                   for k in (active, "answer_correct_v2", "stop_explained_v2")))
            if self.method["selected_variant"] == "public97_rule_plus":
                require(type(r.get("utility")) is bool and r["utility"] is raw["score"].get("utility") is r["stc"],
                        f"Missing or changed public97 utility for {jid}")
            require(fo._is_live_worker_payload(raw) and not raw.get("synthetic_fixture") and r["answer"] == raw["answer"]
                    and v1_same and v2_same, f"Stale outcome for {jid}")
        return rows

    def rescore(self, dest):
        rows = []
        for jid, original in self.existing().items():
            path = self.out / "workers" / (jid + ".json")
            row = self.outcome(self.jobs[jid], load(path), path, rescoring=True)
            row["collection_scorer_sha256"] = original["scorer_sha256"]
            rows.append(row)
        require(rows, "No outcomes to rescore")
        with dest.open("x", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")

    def settle_failure(self, job, plan, status, raw):
        """Archive one failed attempt under interrupted_attempts/<job>/attempt_NN/ and ledger it. Returns (class, count)."""
        jid = job["job_id"]
        cls, detail = failure_class(raw)
        root = self.out / "interrupted_attempts" / jid
        n = len(list(root.glob("attempt_*"))) + 1 if root.exists() else 1
        dest = root / f"attempt_{n:02d}"
        dest.mkdir(parents=True)
        worker = self.out / "workers" / (jid + ".json")
        for src, name in ((self.out / "failed_attempts" / f"{jid}.json", "failed_attempt.json"), (worker, "worker_receipt.json"),
                          (self.out / "claims" / jid, "claim"), (self.out / "claims" / (jid + ".started"), "claim.started"),
                          (Path(str(worker) + ".usage.jsonl"), "usage.jsonl")):
            if src.exists():
                src.rename(dest / name)
        count = plan.record(job, cls, f"{status or 'exit_0'}: {detail}", dest.relative_to(self.out).as_posix())
        plan.strike(job, cls, time.time())
        if cls == "transient" and count <= RETRY_CAP:
            action = "retry inside this wave after backoff"
        elif cls == "unknown":
            action = "deferred for inspection; never re-issued automatically"
        elif count <= RETRY_CAP:
            action = "deferred; one more attempt in a later recovery round"
        else:
            action = "deferred; retry cap reached"
        sig = {k: raw.get(k) for k in ("error", "error_detail", "n_tool_steps", "canonical_state_unchanged",
                                       "final_present", "answer_length", "elapsed_s")} if isinstance(raw, dict) else None
        (dest / "INTERRUPTION.md").write_text(
            f"# Technical interruption {n}: {jid} — {cls} (archived {datetime.now(timezone.utc).isoformat()})\n\n"
            f"- status {status or 'exit_0'}; scheduler failure count {count} (cap {RETRY_CAP} retries per job); action: {action}.\n"
            f"- receipt: {json.dumps(sig, ensure_ascii=False, default=str)}\n"
            f"- class {cls}: {detail}. Archived attempts are never counted as outcomes.\n", encoding="utf-8")
        return cls, count

    def prior_segment(self):
        """The frozen earlier segment this run continues (FORMAL88_PRIOR_SEGMENT + FORMAL88_PRIOR_SEGMENT_SHA256, set by the
        supervisor from its own arguments), so the inner gate sees the same rows and the same five-row blocks as the
        supervisor's outer gate; a block that spans the segment boundary is then reviewable through the sealed entry."""
        path, digest = os.environ.get("FORMAL88_PRIOR_SEGMENT"), os.environ.get("FORMAL88_PRIOR_SEGMENT_SHA256")
        require(bool(path) == bool(digest), "FORMAL88_PRIOR_SEGMENT and FORMAL88_PRIOR_SEGMENT_SHA256 go together")
        if not path:
            return None
        from formal88_checkpoint_audit import load_prior_segment
        return load_prior_segment(Path(path), digest, records(self.results) if self.results.exists() else [])

    def live(self, limit):
        """Returns 0 (wave done), 3 (nothing executable while jobs remain: wait plan armed, see wait_state.json) or
        4 (every remaining job is exhausted or deferred for inspection, or the wave halted on technical anomalies)."""
        self.verify_preflight()
        done = self.existing()
        queue = pending_jobs(self.jobs, done)
        plan = Schedule(self.out)
        recovered = False
        prior = self.prior_segment()
        # Never reissue an interrupted API request. A completed orphan is replayed before any new work; a failed or
        # unverifiable attempt is classified from its receipt, archived and either retried under the cap or deferred.
        for job in queue[:]:
            jid = job["job_id"]
            path = self.out / "workers" / (jid + ".json")
            failed = self.out / "failed_attempts" / f"{jid}.json"
            claim, usage = self.out / "claims" / jid, Path(str(path) + ".usage.jsonl")
            if path.exists():
                raw = load(path)
                if not raw.get("error") and not raw.get("partial_progress") and not failed.exists():
                    row = self.outcome(job, raw, path)
                    require(row["valid"], f"Invalid orphan {jid}, inspect worker")
                    append(self.results, row)
                    queue.remove(job)
                    recovered = True
                    print(f"recovered {jid}", flush=True)
                    continue
            elif not (failed.exists() or claim.exists() or usage.exists()):
                continue
            cls, count = self.settle_failure(job, plan, load(failed).get("failure") if failed.exists() else None,
                                             raw if path.exists() else None)
            print(f"{cls} attempt archived for {jid} (failure {count})", flush=True)
        plan.save()
        if recovered:
            print("Recovered completed workers. Recheck the checkpoint before issuing any new requests.")
            return 0
        if self.results.exists():
            from formal88_supervised_run import evaluate_gates
            gate = evaluate_gates(self.results, scorer_v2=self.v2_profile, prior_rows=prior)
            require(gate["passed"], f"Pending checkpoint: {gate['stop_reasons']}")
        if not queue:
            return 0
        now = time.time()
        executable = [j for j in queue if plan.admissible(j, now)]
        if not executable:
            code = plan.blocked(now, after_wave=False)
            plan.save()
            print(f"Nothing executable while {len(queue)} jobs remain: " + ("wait plan armed, see wait_state.json" if code == 3
                  else "every remaining job is exhausted or deferred for inspection"), flush=True)
            return code
        require(0 < limit <= 60, "One invocation may issue 1 to 60 new jobs")
        creds = credentials(sys.stdin.readline().strip(), {j["model"] for j in self.jobs.values()}, os.environ.get("OPENAI_BASE_URL"))
        (self.out / "claims").mkdir(exist_ok=True)
        (self.out / "workers").mkdir(exist_ok=True)
        # Worker processes have independent module globals. Only this parent appends outcomes.
        def launch(job):
            jid = job["job_id"]
            while True:
                with (self.out / "claims" / jid).open("x", encoding="utf-8") as stream:
                    json.dump(self.stamps(job), stream)
                cmd = [sys.executable, "-B", self.runner.__file__, "--worker-job", jid,
                       "--out-dir", str(self.out), "--run-commit", self.identity["worker_run_commit"]]
                if self.plus:
                    cmd.extend(["--data-dir", str(self.data), "--jobs-file", self.jobs_file])
                c = creds[job["model"]]
                env = dict(os.environ, OPENAI_API_KEY=c["key"], OPENAI_BASE_URL=c["url"], OPENAI_MODEL_ID=c["model"])
                env.pop("OPENAI_ENDPOINT_BODY", None)
                env.pop("OPENAI_ENDPOINT_DROP", None)
                if c["body"]:
                    env["OPENAI_ENDPOINT_BODY"] = json.dumps(c["body"], sort_keys=True)
                if c.get("drop"):
                    env["OPENAI_ENDPOINT_DROP"] = ",".join(c["drop"])
                try:
                    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1200)
                    status = f"exit_{proc.returncode}" if proc.returncode else None
                except (subprocess.TimeoutExpired, OSError) as exc:
                    status = type(exc).__name__
                path = self.out / "workers" / (jid + ".json")
                if status:
                    fo.dump(self.out / "failed_attempts" / f"{jid}.json", dict(**self.stamps(job), failure=status))
                raw = load(path) if path.exists() else None
                if not status and raw is not None and not raw.get("error") and not raw.get("partial_progress"):
                    return path
                cls, count = self.settle_failure(job, plan, status, raw)
                if cls == "transient" and count <= RETRY_CAP:
                    wait = backoff_seconds(raw, count)
                    print(f"transient failure for {jid} ({count}/{RETRY_CAP}), retrying in {wait:.0f}s", flush=True)
                    time.sleep(wait)
                    continue
                print(f"deferred {jid}: {cls} (failure {count})", flush=True)
                return None

        wave = executable[:limit]
        verified = set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            for i in range(0, len(wave), 2):
                reason = plan.stop_reason()
                if reason:
                    print(f"Wave halted ({reason}); {len(wave) - i} jobs of this wave stay unissued", flush=True)
                    break
                pending = [(j, pool.submit(launch, j)) for j in wave[i:i + 2] if plan.admissible(j, time.time())]
                if not pending:
                    continue
                for job, future in pending:
                    path = future.result()
                    if path is None:
                        continue
                    row = self.outcome(job, load(path), path)
                    append(self.results, row)
                    require(row["valid"], f"Incomplete worker {job['job_id']}")
                    plan.healthy(job)
                    verified.add(job["job_id"])
                    print(f"verified {job['job_id']}", flush=True)
                plan.save()
        remaining = [j for j in queue if j["job_id"] not in verified]
        if plan.halted():
            plan.save()
            print(f"Halted: {plan.wave_unknown} attempts without an inert receipt this wave; inspect interrupted_attempts/ "
                  f"(class unknown) before any recovery", flush=True)
            return 4
        if verified:
            plan.reset()
        if remaining and (not verified or not [j for j in remaining if plan.admissible(j, time.time())]):
            code = plan.blocked(time.time(), after_wave=True)
            plan.save()
            print(f"{len(remaining)} jobs remain, none executable now: " + ("wait plan armed, see wait_state.json" if code == 3
                  else "wait plan exhausted"), flush=True)
            return code
        return 0

    def child(self, jid):
        job = self.jobs[jid]
        require(load(self.out / "claims" / jid) == self.stamps(job), "Invalid reservation")
        receipt = load(self.out / "preflight_lock.json")
        require(receipt == {**self.identity, "preflight_sha256": sha(self.pf), "jobs": len(self.jobs),
                            "api_calls": 0}, "Unverified preflight")
        with (self.out / "claims" / (jid + ".started")).open("x"):
            pass
        self.worker(job, live=True)


def entrypoint(runner, expansion):
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build-manifest" if expansion else "--build-method-lock", dest="build", action="store_true")
    mode.add_argument("--preflight-all", "--preflight", dest="preflight", action="store_true")
    if expansion:
        mode.add_argument("--smoke", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--rescore", action="store_true")
    mode.add_argument("--worker-job", metavar="JOB_ID", help=argparse.SUPPRESS)
    parser.add_argument("--run-commit", default=os.environ.get("FORMAL88_RUN_COMMIT"))
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--limit", type=int, default=60)
    parser.add_argument("--dest", type=Path)
    if expansion:
        parser.add_argument("--data-dir", type=Path, required=True)
        parser.add_argument("--jobs-file", choices=(MAIN, DIAG), default=MAIN)
    args = parser.parse_args()
    data = args.data_dir if expansion else Path(os.environ["FORMAL88_DATA_DIR"])
    require(re.fullmatch("[a-f0-9]{40}", args.run_commit or ""), "Specify --run-commit with the full SHA")
    if args.build:
        if expansion:
            ex.build_manifest(data, run_commit=args.run_commit)
        else:
            ex.build_formal88_v2_lock(Path(os.environ["FORMAL88_METHOD_LOCK"]), data / "graphs", args.run_commit,
                                      variant=METHOD_PROFILE["variant"])
        return 0
    require(args.out_dir is not None and not args.out_dir.resolve().is_relative_to(data.resolve()),
            "Use an explicit output directory outside the frozen data root")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    session = Session(runner, expansion, data, args.out_dir, getattr(args, "jobs_file", None), args.run_commit)
    if args.worker_job:
        session.child(args.worker_job)
        return 0
    import fcntl  # The experiment runs in the Linux Docker image, including on Windows hosts.
    code = 0
    with (args.out_dir / ".session.lock").open("a") as guard:
        fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        if getattr(args, "smoke", False):
            session.smoke()
        elif args.preflight:
            session.preflight()
        elif args.rescore:
            session.rescore(args.dest or (args.out_dir / "outcomes_rescored.jsonl"))
        else:
            code = session.live(args.limit) or 0   # 3 = wait plan armed, 4 = nothing left to try (see Schedule)
    return code
