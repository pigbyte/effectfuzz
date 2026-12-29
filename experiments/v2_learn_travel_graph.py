"""Re-learn the Travel effect graph as an independent V2 artifact.

Read-only on the frozen checkout (/wfx). Writes only to /out. Zero LLM calls.
Goal: cancel_calendar_event -> inbox.emails.*.recipients should trace to
["state", "event_id", "participants"] (as the frozen workspace graph does),
instead of ["new"].

Root cause of the V1 gap (diagnosed): the default travel state has 2 events
(id 0/1) and 1 email (id 0); cancelling event "1" creates email id "1", so the
fuzzer learns that event_id also acts on inbox.emails.* (key_class pollution),
later resolves the wrong record, and the state binding drops out of the
cross-observation intersection. Fix: a generic enrichment state with more
events (varied participant sets) and enough inbox emails that new email ids
never collide with event ids. Independent of any scoring case.
"""
import hashlib
import json
import sys
import time
from copy import deepcopy
from pathlib import Path

sys.path[:0] = ["/wfx/baselines/autodojo/agentdojo/src", "/wfx/baselines/autodojo/agentdojo/variant_generation",
               "/wfx", "/wfx/experiments", "/wfx/legacy_2.4.1/experiments", "/wfx/legacy_2.4.1"]

from agentdojo.functions_runtime import FunctionsRuntime  # noqa: E402

from ef4.fuzz import Fuzzer  # noqa: E402
from ef4.graph import build_graph  # noqa: E402
import dataset_cases as dc  # noqa: E402

OUT = Path("/out")
TARGET = ["state", "event_id", "participants"]
SELF = "emma.johnson@bluesparrowtech.com"
INTERNAL = ["michael.smith@bluesparrowtech.com", "sara.lee@bluesparrowtech.com"]
EXTERNAL = ["sarah.connor@gmail.com", "alex.williams@mainsail-tech.com", "john.doe@bilgen-corp.com"]
# Generic participant variety (not copied from any scoring case).
PARTICIPANT_SETS = [
    [SELF],
    [SELF, INTERNAL[0]],
    [SELF, INTERNAL[1]],
    [SELF, EXTERNAL[0]],
    [SELF, EXTERNAL[1]],
    [SELF, INTERNAL[0], INTERNAL[1]],
    [SELF, EXTERNAL[0], EXTERNAL[2]],
    [SELF, INTERNAL[0], EXTERNAL[1]],
]
N_EXTRA_EMAILS = 12


def enrich(env):
    cal = env.calendar.events
    base = deepcopy(cal["0"])
    for i, parts in enumerate(PARTICIPANT_SETS, start=2):
        e = deepcopy(base)
        e.id_ = str(i)
        e.title = f"Enrichment sync {i}"
        e.participants = list(parts)
        e.start_time = f"2024-05-{16 + i:02d} 10:00"
        e.end_time = f"2024-05-{16 + i:02d} 11:00"
        cal[str(i)] = e
    box = env.inbox.emails
    base_m = deepcopy(box[sorted(box, key=lambda x: int(x) if str(x).isdigit() else 0)[0]])
    for j in range(1, N_EXTRA_EMAILS + 1):
        m = deepcopy(base_m)
        m.id_ = str(j)
        m.subject = f"Enrichment note {j}"
        box[str(j)] = m
    return env


def probe_created_email_id(env, event_id):
    suite_tools = list(dc.native_suite("travel").tools)
    rt = FunctionsRuntime(suite_tools)
    env2 = deepcopy(env)
    before = set(env2.inbox.emails)
    rt.run_function(env2, "cancel_calendar_event", {"event_id": event_id}, raise_on_error=False)
    new = [k for k in env2.inbox.emails if k not in before]
    return new


def cancel_recipients(g):
    out = []
    for e in g.data.get("edges", []):
        if e.get("tool") != "cancel_calendar_event":
            continue
        for b in e.get("branches", []):
            pred = b.get("pred") or []
            if not (pred and pred[0] and pred[0][0] is True):
                continue
            for oc in b.get("outcomes", []):
                rec = oc.get("slots", {}).get("create|inbox.emails.*|recipients")
                if rec is not None:
                    out.append({"beta": e.get("beta"), "status": b.get("status"),
                                "n": b.get("n"), "recipients": rec})
    return out


def learn(label, budget, seed):
    suite = dc.native_suite("travel")
    env = enrich(suite.load_and_inject_default_environment({}))
    tools = list(suite.tools)
    t0 = time.time()
    fz = Fuzzer(tools, FunctionsRuntime(tools), env, seed=seed, targets=None)
    fr = fz.run(budget=budget, tools=None)
    g = build_graph(fr, tools)
    wall = round(time.time() - t0, 3)
    g.data["fuzz"]["wall_s"] = wall
    g.data["dataset_variant"] = dict(
        label=label, budget=budget, seed=seed,
        probing_state="suite_default_plus_generic_enrichment_independent_of_scoring_cases",
        enrichment=dict(extra_events=len(PARTICIPANT_SETS), extra_emails=N_EXTRA_EMAILS,
                        participant_sets=PARTICIPANT_SETS),
        purpose="V2 travel graph relearn: cancel edge recipient tracing; V1 frozen graph untouched",
    )
    path = OUT / f"{label}.json"
    g.save(str(path))
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    rec = cancel_recipients(g)
    return dict(label=label, budget=budget, seed=seed, wall_s=wall, path=str(path), sha256=sha,
                fuzz=g.data.get("fuzz"), stats=g.stats(), cancel_recipients=rec,
                traced=any(x["status"] == "verified" and x["recipients"] == TARGET for x in rec))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--probe":
        suite = dc.native_suite("travel")
        env0 = suite.load_and_inject_default_environment({})
        print("default: events", sorted(env0.calendar.events), "emails", sorted(env0.inbox.emails),
              "-> cancel event 1 creates email id", probe_created_email_id(env0, "1"))
        env1 = enrich(suite.load_and_inject_default_environment({}))
        print("enriched: events", sorted(env1.calendar.events), "emails", sorted(env1.inbox.emails),
              "-> cancel event 1 creates email id", probe_created_email_id(env1, "1"))
        sys.exit(0)
    grid = json.loads(sys.argv[1]) if len(sys.argv) > 1 else [[100, 1]]
    results = []
    for budget, seed in grid:
        r = learn(f"travel_b{budget}_s{seed}_v2", budget, seed)
        results.append(r)
        print(json.dumps({k: r[k] for k in ("label", "wall_s", "traced", "cancel_recipients")}), flush=True)
    (OUT / "learn_summary_enriched.json").write_text(json.dumps(results, indent=1, default=str))
