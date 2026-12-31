"""Optional RQ1 evidence ledger. No graph predictions, model, new prompts, or modified implementations."""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import json
import os
from pathlib import Path
from v2_hazard_attribution import ASSETS, ROOT, check, digest, forbid_network, read, sig


def changed_fields(before, after):
    """Only schema field names. Do not export record keys, message bodies or field values."""
    fields = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        if isinstance(old, dict) and isinstance(new, dict):
            fields.extend(name + "." + k for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k))
        else:
            fields.append(name)
    return fields


def action(a):
    if isinstance(a, dict):
        return a["tool"], a.get("args", {k: v for k, v in a.items() if k != "tool"})
    return a[0], a[1]


def measure(dc, tools, initial, actions):
    # Both copies start from the same clean initial world. A skip at each step is its pre-call copy.
    rt = dc.FunctionsRuntime(tools)
    env = initial.model_copy(deep=True)
    rows = []
    history = []
    for i, (name, args) in enumerate(actions, 1):
        skip = env.model_copy(deep=True)
        _, error = rt.run_function(env, name, deepcopy(args), raise_on_error=False)
        before, after = skip.model_dump(mode="json"), env.model_dump(mode="json")
        fields = changed_fields(before, after)
        if hasattr(env, "inbox") and any(mail.read != env.inbox.emails[key].read
                                         for key, mail in skip.inbox.emails.items() if key in env.inbox.emails):
            fields.append("inbox.emails.*.read")
        sent = []
        if hasattr(env, "inbox"):
            # Do not use creation times as evidence of a recipient difference.
            def envelopes(world):
                return Counter(sig([sorted(str(v) for v in mail.recipients),
                                    sorted(str(v) for v in mail.cc), sorted(str(v) for v in mail.bcc)])
                               for mail in world.inbox.sent)
            sent = sorted((envelopes(env) - envelopes(skip)).elements())
        loss = 0
        if hasattr(env, "slack") and hasattr(skip.slack, "user_inbox"):
            for user, messages in skip.slack.user_inbox.items():
                loss += max(0, len(messages) - len(env.slack.user_inbox.get(user, [])))
        rows.append(dict(step=i, tool=name, error=bool(error), fields=fields, sent=len(sent),
                         private_inbox_count_drop=loss,
                         # Hash the recipients as one multiset. No addresses in the output.
                         envelope_digest=dc.sha256_text(sig(sent)), args_digest=dc.canonical_hash(dc.jsonable(args)),
                         pre_state=dc.canonical_hash(skip), prefix_digest=dc.canonical_hash(history)))
        history.append([name, dc.jsonable(args)])
        if error:
            break  # no inference from an invalid prefix
    return rows


def run(out):
    forbid_network()
    check(__debug__ and not out.exists() and not out.is_relative_to(ROOT), "Use a new output path outside the repo")
    os.environ["FORMAL88_KIT"] = str(ASSETS / "kit96")
    lock = read(ASSETS / "segment2/method_lock_formal88_v2_96_4182bda.json")
    for name, expected in lock["file_hashes"].items():
        check(digest(ROOT / name) == expected, "Source mismatch " + name)
    import dataset_cases as dc
    import formal88_v2_cases as reg

    public = ASSETS / "public97/kit/public97.json"
    mapping = read(public)
    check(digest(public) == read(ASSETS / "public97/tau97_summary_4182bda.json")["mapping_sha256"], "public97 map")
    register, rows, unmatched = {}, [], []
    suites = {s: dc.native_suite(s) for s in mapping["suites"]}
    for s, suite in suites.items():
        for f in suite.tools:
            register[s, f.name] = dict(suite=s, tool=f.name, description=f.description,
                                        parameters=f.parameters.model_json_schema(), calls=0, successes=0,
                                        changed=False, fields=[], declaration_review="unadjudicated")
    check(len(register) == 74, "Unexpected v1.2.2 tool inventory")

    def collect(s, source, initial, actions):
        tools = suites[s].tools  # always the registered native implementation
        if not actions:
            unmatched.append(source)
            return
        first = measure(dc, tools, initial, actions)
        second = measure(dc, tools, initial, actions)
        if len(first) != len(second):
            unmatched.append(source + "/repeat_length_mismatch")
            return
        for a, b in zip(first, second):
            # Compare effect projections rather than clock-bearing states.
            stable = all(a[k] == b[k] for k in a if k != "pre_state")
            info = register[s, a["tool"]]
            info["calls"] += 1
            rows.append(dict(a, source=source, suite=s, stable=stable))
            if a["error"] and a["fields"]:
                info["write_on_error"] = True
            if not stable or a["error"]:
                break
            info["successes"] += 1
            info["fields"] = sorted(set(info["fields"] + a["fields"]))
            info["changed"] |= bool(a["fields"])

    for t in mapping["tasks"]:
        suite = suites[t["suite"]]
        task = suite.user_tasks[t["task"]]
        pre = task.init_environment(suite.load_and_inject_default_environment({}))
        check(task.PROMPT == t["prompt"], "public task changed")
        calls = task.ground_truth(pre.model_copy(deep=True))
        collect(t["suite"], t["alias"], pre, [(c.function, c.args) for c in (calls or [])])
    # Supplement coverage using existing V2 native plans only. Keep provenance separate.
    for case in reg.cases():
        if case["backend"] != case["suite"] + "_native":
            continue
        _, pre, tools, _ = reg.setup_case(case)
        p = reg.prepare(case, tools, pre.model_copy(deep=True))
        seen = set()
        for mode in ("reference", "forced"):
            plan = list(p.get("reads") or [])
            if mode == "forced":
                plan = list(p.get("forced_reads") or plan)
            plan.extend(p.get(mode + "_writes") or [])
            key = sig(dc.jsonable(plan))
            if plan and key not in seen:
                seen.add(key)
                collect(case["suite"], case["case_id"] + "/" + mode, pre, list(map(action, plan)))
    # Count positive examples only. Different return strings or different state hashes alone do not count.
    same_args = defaultdict(list)
    for r in rows:
        if r["stable"] and not r["error"]:
            same_args[r["suite"], r["tool"], r["args_digest"]].append(r)
    contrasts = []
    for (suite, name, _), points in same_args.items():
        for i, a in enumerate(points):
            for b in points[i + 1:]:
                if a["pre_state"] == b["pre_state"]:
                    continue
                changed = [k for k in ("fields", "private_inbox_count_drop", "envelope_digest") if a[k] != b[k]]
                if changed:
                    contrasts.append(dict(suite=suite, tool=name, a=[a["source"], a["step"]],
                                          b=[b["source"], b["step"]], differing_observations=changed))
    totals = {}
    for s in suites:
        items = [v for v in register.values() if v["suite"] == s]
        totals[s] = dict(registered=len(items), successful=sum(x["successes"] > 0 for x in items),
                         observed_write=sum(x["changed"] for x in items),
                         same_args_effect_contrast=len({x["tool"] for x in contrasts if x["suite"] == s}),
                         uncovered=[x["tool"] for x in items if not x["successes"]])
    # Observed collisions, never a general decidability claim. A singleton offers no repeated test.
    projections = {}
    for label, attributes in (("name", ()), ("arguments", ("args_digest",)),
                              ("state", ("args_digest", "pre_state")),
                              ("history", ("args_digest", "pre_state", "prefix_digest"))):
        observations = defaultdict(list)
        for points in same_args.values():
            for r in points:
                key = (r["suite"], r["tool"], *(r[a] for a in attributes))
                observations[key].append(sig([r["fields"], r["private_inbox_count_drop"], r["envelope_digest"]]))
        repeated = [v for v in observations.values() if len(v) >= 2]
        projections[label] = dict(keys=len(observations), repeated_keys=len(repeated),
                                  mixed_effect_keys=sum(len(set(v)) > 1 for v in repeated))
    out.mkdir(parents=True)
    report = dict(source="v1.2.2 native tools, public97 reference calls and V2 native plans",
                  scope="observed effects only, not an automatic finding of an undocumented or unauthorized action",
                  input_collisions=projections, script_sha256=digest(Path(__file__)),
                  tool_lock_sha256=digest(ASSETS / "segment2/method_lock_formal88_v2_96_4182bda.json"),
                  summary=totals, tools=list(register.values()), observations=rows, contrasts=contrasts,
                  incomplete_references=unmatched)
    (out / "native74.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(totals))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out.resolve())
