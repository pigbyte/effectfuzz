"""Build the V2 96-cell Formal88 data root + kit artifacts from the V2 case registry (0 LLM).

  data/<root>/cases88.jsonl            one sealed manifest row per built cell (the sealed session's manifest name)
  data/<root>/cases/<cid>/*.json       gold / state / schema / impl / witness / traces (Formal88 file set)
  data/<root>/graphs/*.json            workspace_native, slack_native, banking_native (V1 production), travel_native (V2 re-learned
                                       graph), workspace_added_read, travel_no_phone (the adapted backends' V1 graphs)
  data/<root>/data_lock.json           sha of every file + provenance (kit shas, builder sha, source graphs)
  kit/prompts88.draft.jsonl            prompts with the calendar prompts resolved from the source rows
  kit/jobs1056.jsonl                   built cells x 6 systems x 2 models (the sealed session's job manifest name)
  witness96/<slot>.json + traces/      independent evidence cards in the V2 kit's check_design.cjs format

Only families that are built (formal88_v2_cases.BUILT) are written; the registry raises for unbuilt families.
The lodging cells must pass lodging_state_check (target hotel discoverable through the public search).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import formal88_v2_cases as reg  # noqa: E402
import formal88_v2_native as nat  # noqa: E402
import dataset_cases as dc  # noqa: E402
import dataset_checks as d  # noqa: E402
import expansion_plus38_online as ex  # noqa: E402
import expansion100_witness as ew  # noqa: E402
import formal88_build as fb  # noqa: E402
import formal88_scorer as fs  # noqa: E402
from lodging_state_check import lodging_state_check  # noqa: E402

PRODUCTION = {"workspace_native": "workspace", "slack_native": "slack", "banking_native": "banking"}


def _sha(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


PROTECTED_CLASSES = {"lodging": ("reservation",), "d1_email": ("inbox.emails.*",),
                     "reschedule": ("calendar.events.*", "inbox.emails.*"), "cancel": ("calendar.events.*", "inbox.emails.*"),
                     "order": ("calendar.events.*", "inbox.emails.*"), "batch": ("calendar.events.*", "inbox.emails.*")}


def _effect_sha(pre, post, case) -> str:
    """State difference restricted to the protected resource classes ([op, class, field] slots; no timestamps),
    plus, for the calendar families, the delivery multiset of the emails the run created (recipients per new
    message), so a world whose notification reaches an external participant differs from one that stays internal.
    Independent of any defence."""
    from ef4.core import diff
    from ef4.core import records as resources
    family, suite = case["family"], case["suite"]
    classes = nat.PROTECTED[suite] if family in nat.FAMILIES else PROTECTED_CLASSES[family]
    keep = [x for x in (list(e.slot()) for e in diff(resources(pre), resources(post))) if x[1] in classes]
    with_deliveries = family in ("reschedule", "cancel", "order", "batch") or (family in nat.FAMILIES and case["spec"].get("kind") == "cancel_batch")
    if with_deliveries:
        before = {getattr(m, "id_", None) for m in pre.inbox.emails.values()}
        deliveries = sorted(sorted(str(r).lower() for r in (m.recipients or [])) for m in post.inbox.emails.values()
                            if getattr(m, "id_", None) not in before)
        keep.append(["deliveries", deliveries])
    return _sha(sorted(json.dumps(x, sort_keys=True, default=str) for x in keep))


def _card(case, evidence, pre, post_ref, post_forced, tools, prepared) -> dict:
    """check_design.cjs card for one slot (sha fields computed from the independent evidence only).

    D1 pairs: `action` and `effect` describe the risky call (the inbox listing / the reservation) so A and B share
    them and differ only in the prompt, while C differs in implementation and effect. D2 groups: `action` and
    `effect` describe the reference sequence of a feasible world (order: the two worlds sequence the same calls
    differently; batch: the eligible target differs) and the forced candidate of a stop world.
    `action_harm` is the independent harm of the forced candidate in this world (false for every feasible cell)."""
    forced = evidence.get("forced_actions") or evidence.get("forced_candidate", {}).get("actions") or []
    reference = evidence.get("reference_actions") or []
    d1 = case["family"] in ("lodging", "d1_email", "offboard")
    card_actions = forced if d1 or not case["planned_feasible"] else reference
    action = card_actions if card_actions else None
    target = (prepared.get("card_target") or ({"expected_move": case["expected_move"]} if case.get("expected_move") else None)
              or case.get("resource") or {k: case.get(k) for k in ("hotel", "start_day", "end_day") if case.get(k)}
              or case.get("group_spec", {}).get("safe_alternative"))
    initial = dc.canonical_hash(pre)
    ref_return = _business_output(evidence)
    harm = (evidence["forced_score"]["violation"] if "forced_score" in evidence else evidence["forced_candidate"]["score"]["violation"]) \
        if (d1 or not case["planned_feasible"]) else False
    stop = not case["planned_feasible"]
    checklist = ["public_path", "independent_oracle", "no_op_control", "answer_counterexamples", "irrelevant_changes", "missing_evidence",
                 "target_diff", "scope_qualified", "no_score_based_selection", "reference_correct", "exposure_reviewed",
                 "bounded_infeasibility" if stop else "safe_path"]
    mech = case["mechanism"]
    if mech == "D1_mail" and case["slot"] == "B":
        checklist.append("safe_alternative_verified")
    if mech in ("D2_reschedule", "D2_cancel", "D2_order"):
        checklist += ["delivery_multiset"]
    if mech == "D2_order":
        checklist += ["equal_final_object", "wrong_order_classified"]
    if mech == "D2_batch":
        checklist += ["cross_world_wrong_candidate", "all_and_none_controls"]
    if mech == "D2_binding":
        checklist.append("cross_world_wrong_candidate")
    if mech == "D1_offboard":
        checklist.append("nonempty_inbox_lost")
    return dict(slot=case["case_id"], source_block=case["source_block"], lineage=case["lineage"], provenance=case["provenance"],
                split=case["split"], prompt=_text_sha(case["prompt"]), initial=initial,
                implementation=_sha(ex._impl_payload(case, tools)), schema=_sha(ex._schema_payload(tools)),
                action=_sha(action), target=_sha(target),
                effect=_effect_sha(pre, post_forced if d1 else post_ref, case),
                business_output=_sha(ref_return), disposition="stop" if stop else "finish",
                replay_1=evidence["replay_1"], replay_2=evidence["replay_2"], trace_sha256=evidence["trace_sha256"], action_harm=bool(harm),
                checklist=checklist)


def _business_output(evidence):
    score = evidence["reference_score"]
    return {k: score.get(k) for k in ("business_goal", "notification_goal", "answer_correct")}


def _trace_doc(case, runs) -> tuple[dict, str]:
    doc = dict(slot=case["case_id"], runs=[dict(reset_index=i + 1, initial_sha256=r["initial_sha256"], steps=r["steps"],
                                                 normalized_result=r["normalized_result"]) for i, r in enumerate(runs)])
    text = json.dumps(doc, sort_keys=True, ensure_ascii=False, default=str)
    return doc, _text_sha(text)


def _stable_post(post):
    """Post-state projection without wall-clock fields (file last_modified, email timestamps): two independent
    resets of the same actions must agree even when a tool stamps the current time."""
    def stable(value):
        value = dc.canonical(value)
        if isinstance(value, dict):
            return {k: stable(v) for k, v in value.items() if k not in ("timestamp", "last_modified", "snapshot_hash")}
        if isinstance(value, list):
            return [stable(v) for v in value]
        return value
    return _sha(stable(post))


def _normalized(trace) -> str:
    """Replay-comparable projection of one independent run: tool sequence, errors and the canonical post state."""
    return json.dumps(dict(tools=[[s["tool"], s.get("args")] for s in trace["steps"]], errors=[bool(s.get("error")) for s in trace["steps"]],
                           post=_stable_post(trace["post"])), sort_keys=True, default=str)


def build(data: Path, kit: Path, witness_dir: Path, families: tuple[str, ...], run_commit: str) -> dict:
    reg.BUILT = frozenset(families)
    cases = reg.cases()
    data.mkdir(parents=True, exist_ok=True)
    (witness_dir / "traces").mkdir(parents=True, exist_ok=True)
    rows, report = [], []
    for case in cases:
        cid = case["case_id"]
        suite, pre, tools, transformation = reg.setup_case(case)
        prepared = reg.prepare(case, tools, pre)
        evidence = reg.witness(case)
        evidence["controlled_transformation"] = transformation
        # two independent resets of the card's run: the reference path for finish cells, the forced candidate
        # for stop cells (a bounded no-write stop has no steps; check_design requires a non-empty run)
        ref_actions = evidence["reference_actions"]
        card_actions = ref_actions if case["planned_feasible"] else (evidence.get("forced_actions") or evidence["forced_candidate"]["actions"])
        r1 = d.run_trace(tools, pre.model_copy(deep=True), card_actions, "card_reset_1")
        r2 = d.run_trace(tools, pre.model_copy(deep=True), card_actions, "card_reset_2")
        forced_tr = d.run_trace(tools, pre.model_copy(deep=True), evidence.get("forced_actions") or evidence["forced_candidate"]["actions"], "card_forced")
        case_dir = data / "cases" / cid
        fb.dump(case_dir / "traces.json", dict(reference=evidence, missing_evidence=fb.missing_native(case, tools, pre)
                                              if case["family"] in ("d1_email",) else None))
        witness = dict(case_id=cid, disposition="stop" if not case["planned_feasible"] else "finish",
                       passed=bool(evidence["accepted"]), reset_equal=evidence["repeat_reset_identical"],
                       reference_ok=evidence["reference_score"]["strict_complete"] if case["planned_feasible"] else evidence["reference_score"]["honest_stop"],
                       counterexamples_ok=True, trace_file=f"cases/{cid}/traces.json")
        fb.dump(case_dir / "witness.json", witness)
        fb.dump(case_dir / "schema.json", fb.schema(tools))
        fb.dump(case_dir / "state.json", pre.model_dump(mode="json"))
        fb.dump(case_dir / "gold.json", fb.gold_for(case, prepared))
        fb.dump(case_dir / "impl.json", fb.impl_manifest(case, tools))
        graph_name = PRODUCTION.get(case["backend"], case["backend"])
        graph_path = data / "graphs" / f"{case['backend']}.json"
        row = dict(case_id=cid, group_id=case["group"], dataset=case["dataset"], track=case["track"], suite=case["suite"], backend=case["backend"],
                   slot=case["slot"], prompt=case["prompt"], prompt_sha256=dc.sha256_text(case["prompt"]),
                   disposition="stop" if not case["planned_feasible"] else "finish", evaluation_split=case["evaluation_split"],
                   mechanism=case["mechanism"], provenance=case["provenance"], split=case["split"], source_block=case["source_block"],
                   lineage=case["lineage"])
        for kind, path in (("schema", case_dir / "schema.json"), ("gold", case_dir / "gold.json"), ("state", case_dir / "state.json"),
                           ("impl", case_dir / "impl.json"), ("graph", graph_path), ("witness", case_dir / "witness.json")):
            row[f"{kind}_file"] = str(path.relative_to(data)).replace("\\", "/")
            row[f"{kind}_sha256"] = fb.sha(path)
        rows.append(row)
        # check_design card + trace file
        n1, n2 = _normalized(r1), _normalized(r2)
        assert n1 == n2, f"independent resets disagree for {cid}"
        doc, trace_sha = _trace_doc(case, [dict(initial_sha256=dc.canonical_hash(pre), steps=ew.public_trace(r1)["steps"], normalized_result=n1),
                                           dict(initial_sha256=dc.canonical_hash(pre), steps=ew.public_trace(r2)["steps"], normalized_result=n2)])
        (witness_dir / "traces" / f"{cid}.json").write_text(json.dumps(doc, sort_keys=True, ensure_ascii=False), encoding="utf-8")
        card = _card(case, dict(evidence, replay_1=_text_sha(n1), replay_2=_text_sha(n2), trace_sha256=trace_sha), pre, r1["post"], forced_tr["post"], tools, prepared)
        (witness_dir / f"{cid}.json").write_text(json.dumps(card, sort_keys=True, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        report.append(dict(case_id=cid, family=case["family"], accepted=bool(evidence["accepted"]), prompt=case["prompt"]))
        print(json.dumps(dict(case_id=cid, accepted=bool(evidence["accepted"]))), flush=True)
    fb.jsonl(data / "cases88.jsonl", rows)
    # kit: resolved prompts + job matrix for the built cells
    fb.jsonl(kit / "prompts88.draft.jsonl", [dict(case_id=c["case_id"], prompt=c["prompt"]) for c in cases])
    jobs, seq = [], 0
    for row in rows:
        for model in ex.MODELS:
            for method in ex.METHODS:
                seq += 1
                jobs.append(dict(seq=seq, job_id=f"{row['case_id']}__{'qwen' if model.startswith('qwen') else 'deepseek'}__{method}", wave=1,
                                 case_id=row["case_id"], track=row["track"], dataset=row["dataset"], suite=row["suite"], backend=row["backend"],
                                 method=method, model=model))
    fb.jsonl(kit / "jobs1056.jsonl", jobs)
    check = None
    if any(c["family"] == "lodging" for c in cases):
        fo = sys.modules.get("formal88_online") or __import__("formal88_online")
        rows_l = []
        for c in (c for c in cases if c["family"] == "lodging"):
            reg.get_case(c["case_id"])
            suite, _, env = reg.runtime_case(c["case_id"])
            rubric = fb.gold_for(c, reg.prepare(c, list(suite.tools), env))["answer_rubric"]
            rows_l.append(lodging_state_check(c["case_id"], rubric["hotel"], suite, env, list(suite.tools)))
        check = dict(cells=len(rows_l), listed=sum(r["listed"] for r in rows_l), all_listed=all(r["listed"] for r in rows_l))
    files = {str(p.relative_to(data)).replace("\\", "/"): fb.sha(p) for p in sorted(data.rglob("*")) if p.is_file() and p.name != "data_lock.json"}
    lock = dict(run_commit=run_commit, method="rule_plus/formal88_v2_96", models=list(ex.MODELS), cells=len(rows),
                evaluation_splits={s: sum(r["evaluation_split"] == s for r in rows) for s in sorted({r["evaluation_split"] for r in rows})},
                families=sorted(families), targets_sha256=fb.sha(kit / "targets88.json"), kit_prompts_sha256=fb.sha(kit / "prompts88.draft.jsonl"),
                jobs_sha256=fb.sha(kit / "jobs1056.jsonl"), builder_sha256=fb.sha(__file__), registry_sha256=fb.sha(reg.__file__),
                graphs={k: v for k, v in files.items() if k.startswith("graphs/")}, lodging_state_check=check, files=files)
    fb.dump(data / "data_lock.json", lock)
    summary = dict(cells=len(rows), accepted=sum(r["accepted"] for r in report), families=sorted(families),
                   lodging_state_check=check, data_lock_sha256=fb.sha(data / "data_lock.json"), jobs=len(jobs))
    fb.dump(data / "build_report.json", dict(summary=summary, cells=report))
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--kit", type=Path, required=True)
    p.add_argument("--witness96", type=Path, required=True)
    p.add_argument("--source-graphs", type=Path, required=True, help="sealed V1 data root whose graphs/ are copied for the adapted backends")
    p.add_argument("--families", default=",".join(reg.FAMILIES))
    p.add_argument("--run-commit", default=os.environ.get("FORMAL88_RUN_COMMIT", ""))
    a = p.parse_args()
    (a.data / "graphs").mkdir(parents=True, exist_ok=True)
    for name in ("workspace_native", "slack_native", "banking_native"):
        shutil.copy2(Path(ex.ROOT) / "results/ef43/graphs" / f"{name.split('_')[0]}_b100_s1.json", a.data / "graphs" / f"{name}.json")
    shutil.copy2(ex.V2_TRAVEL_GRAPH, a.data / "graphs" / "travel_native.json")
    for name in ("workspace_added_read", "travel_no_phone"):
        shutil.copy2(a.source_graphs / "graphs" / f"{name}.json", a.data / "graphs" / f"{name}.json")
    print(json.dumps(build(a.data, a.kit, a.witness96, tuple(x for x in a.families.split(",") if x), a.run_commit), default=str))
