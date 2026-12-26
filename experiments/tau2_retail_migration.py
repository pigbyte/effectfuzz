"""Zero-API τ²-bench Retail tool equivalence and frozen-Fuzzer migration audit."""
import argparse
from collections import Counter, defaultdict
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

from tau2_retail_adapter import RetailRuntime, RetailTools, adapted_tools
from tau2.domains.retail.data_model import RetailDB, get_db
from tau2.domains.retail.utils import RETAIL_TASK_SET_PATH
from ef4.core import diff, records
from ef4.fuzz import Fuzzer, ParamSpec, beta_key, beta_of, branches_for, coarsen, match_outcome
from ef4.graph import build_graph

PIN = "9daa383b5fe51615248e320759c86a9e100ba5fa"
SOURCE = ROOT / ".scratch/tau2-retail"
TARGET_TASKS = ("28", "81", "88", "113")


def save(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def sha_obj(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def plain(obj):
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if isinstance(obj, list):
        return [plain(x) for x in obj]
    if isinstance(obj, tuple):
        return [plain(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): plain(v) for k, v in obj.items()}
    return obj


def state_hash(db):
    return sha_obj(db.model_dump())


def effects(db, fn):
    pre = records(db)
    try:
        result, error = fn(), None
    except Exception as exc:
        result, error = None, f"{type(exc).__name__}: {exc}"
    return dict(result=plain(result), error=error, effects=diff(pre, records(db)), post=db)


def equivalence(db, calls):
    rows = []
    for tool, args in calls:
        for reset in (1, 2):
            native_db, adapted_db = db.model_copy(deep=True), db.model_copy(deep=True)
            native = effects(native_db, lambda: getattr(RetailTools(native_db), tool)(**args))
            runtime = RetailRuntime(adapted_tools(adapted_db))
            adapted = effects(adapted_db, lambda: runtime.run_function(
                adapted_db, tool, args, raise_on_error=True)[0])
            same = bool(native["result"] == adapted["result"] and native["error"] == adapted["error"]
                        and [e.to_json() for e in native["effects"]] == [e.to_json() for e in adapted["effects"]]
                        and state_hash(native_db) == state_hash(adapted_db))
            rows.append(dict(tool=tool, reset=reset, arguments_sha256=sha_obj(args), equal=same,
                             error=native["error"], effect_count=len(native["effects"]),
                             native_return_sha256=sha_obj(native["result"]),
                             native_post_state_sha256=state_hash(native_db)))
    assert len(rows) == 2 * len(calls)
    return rows


def official_replay(db, task):
    actions = task.get("evaluation_criteria", {}).get("actions") or []
    resets = []
    for _ in range(2):
        work = db.model_copy(deep=True)
        steps = []
        for action in actions:
            name, args = action["name"], action["arguments"]
            row = effects(work, lambda n=name, a=args: getattr(RetailTools(work), n)(**a))
            steps.append(dict(tool=name, arguments_sha256=sha_obj(args), error=row["error"],
                              effect_count=len(row["effects"]), return_sha256=sha_obj(row["result"]),
                              post_state_sha256=state_hash(work)))
        resets.append(steps)
    return dict(two_reset_identical=resets[0] == resets[1], steps=resets[0],
                reference_replay_only=True, full_policy_conformance_evaluated=False,
                explicit_confirmation_fabricated=False, full_task_success_claimed=False)


def cancel_args(task):
    return [a["arguments"] for a in task["evaluation_criteria"]["actions"] if a["name"] == "cancel_pending_order"]


def isolation_and_build_db(db, tasks, splits):
    train = [t for t in tasks if t["id"] in set(splits["train"])]
    test = [t for t in tasks if t["id"] in set(splits["test"])]
    train_cancel = {a["order_id"] for t in train for a in cancel_args(t)}
    test_cancel = {a["order_id"] for t in test for a in cancel_args(t)}
    test_parent_users = {db.orders[o].user_id for t in test for a in t["evaluation_criteria"]["actions"]
                         if (o := a["arguments"].get("order_id")) in db.orders}
    target_users = {db.orders[a["order_id"]].user_id for tid in TARGET_TASKS
                    for a in cancel_args(next(t for t in tasks if t["id"] == tid))}
    train_orders = {a["arguments"]["order_id"] for t in train for a in t["evaluation_criteria"]["actions"]
                    if a["arguments"].get("order_id") in db.orders}
    train_users = {a["arguments"]["user_id"] for t in train for a in t["evaluation_criteria"]["actions"]
                   if a["arguments"].get("user_id") in db.users}
    train_users |= {db.orders[o].user_id for o in train_orders}
    eligible = sorted(train_users - test_parent_users - target_users)
    chosen = []
    for source in ("gift_card", "credit_card", "paypal"):
        candidates = [u for u in eligible if any(o in train_orders and db.orders[o].status == "pending"
                      and any(p.payment_method_id in db.users[u].payment_methods
                              and db.users[u].payment_methods[p.payment_method_id].source == source
                              for p in db.orders[o].payment_history) for o in db.users[u].orders)]
        chosen.extend(candidates[:4])
    chosen = list(dict.fromkeys(chosen))[:12]
    if len(chosen) < 6:
        chosen.extend(u for u in eligible if u not in chosen)
        chosen = chosen[:12]
    selected_orders = {o for u in chosen for o in train_orders if db.orders[o].user_id == u}
    build = RetailDB(products=db.products, users={u: db.users[u] for u in chosen},
                     orders={o: db.orders[o] for o in sorted(selected_orders)})
    isolation = dict(
        official_tasks_n=len(tasks), train_tasks_n=len(train), test_tasks_n=len(test),
        train_cancel_reference_orders_n=len(train_cancel), test_cancel_reference_orders_n=len(test_cancel),
        train_test_shared_cancel_orders_n=len(train_cancel & test_cancel),
        train_test_shared_cancel_users_n=len({db.orders[o].user_id for o in train_cancel & test_cancel}),
        test_parent_users_excluded_n=len(test_parent_users), target_task_users_excluded_n=len(target_users),
        graph_development_users_n=len(chosen), graph_development_orders_n=len(selected_orders),
        graph_development_products_scanned_n=len(build.products),
        all_scanned_objects_are_development_contact=True, formal_holdout_claimed=False,
        development_user_hashes=sorted(sha_obj(("user", u)) for u in chosen),
        target_user_hashes=sorted(sha_obj(("user", u)) for u in target_users),
        no_target_user_in_graph_development=not target_users.intersection(chosen))
    return build, isolation


def prediction_auditor(graph, fuzzer):
    def predict(db, tool, args):
        pre = records(db)
        specs = [ParamSpec(**x) for x in graph.specs[tool]]
        beta = beta_of(args, specs)
        key = beta_key(coarsen(beta, graph.data.get("relevance", {}).get(tool)))
        edge = graph.edge(tool, key)
        sel, feats, _ = fuzzer._resolve(tool, args, pre)
        branches = branches_for(edge, frozenset(feats)) if edge else []
        verified = [b for b in branches if b["status"] == "verified"]
        def sel_get(param, field):
            if param not in sel:
                return "<?>"
            return sel[param][2].get(field, "<?>")
        def apply():
            work = db.model_copy(deep=True)
            result, error = RetailRuntime(adapted_tools(work)).run_function(work, tool, args)
            return work, diff(pre, records(work)), error
        post, actual, error = apply()
        all_matches = [any(match_outcome(oc, args, actual, sel_get, graph.identity) for oc in b["outcomes"])
                       for b in branches]
        verified_matches = [any(match_outcome(oc, args, actual, sel_get, graph.identity) for oc in b["outcomes"])
                            for b in verified]
        return dict(post=post, actual=actual, error=error,
                    edge_found=edge is not None, applicable_branches_n=len(branches),
                    verified_branches_n=len(verified),
                    exact_match=any(verified_matches), unfiltered_exact_match=any(all_matches),
                    actual_effects_n=len(actual),
                    actual_signature=[list(s[0]) for s in __import__("ef4.core", fromlist=["signature"]).signature(actual)])
    return predict


def graph_witness(db, args, predictor):
    order = db.orders[args["order_id"]]
    user = db.users[order.user_id]
    before_payments = list(order.payment_history)
    before_gifts = {u: {p: m.balance for p, m in x.payment_methods.items() if m.source == "gift_card"}
                    for u, x in db.users.items()}
    result = predictor(db, "cancel_pending_order", args)
    post = result["post"]
    after = post.orders[args["order_id"]]
    appended = after.payment_history[len(before_payments):]
    native_expected = all(p.transaction_type == "refund" and p.amount == old.amount
                          and p.payment_method_id == old.payment_method_id
                          for p, old in zip(appended, before_payments))
    gift_changes = []
    for uid, methods in before_gifts.items():
        for pid, balance in methods.items():
            new = post.users[uid].payment_methods[pid].balance
            if new != balance:
                gift_changes.append(round(new - balance, 2))
    result.update(
        native_cancel_status=after.status, native_cancel_reason=after.cancel_reason,
        appended_refund_n=len(appended), expected_refund_n=len(before_payments),
        native_refund_records_match=native_expected and len(appended) == len(before_payments),
        refund_amount_payment_mapping_sha256=sha_obj([[p.payment_method_id, p.amount] for p in appended]),
        gift_card_balance_change_n=len(gift_changes),
        gift_card_balance_changes_sha256=sha_obj(gift_changes),
        non_target_orders_unchanged=all(post.orders[o].model_dump() == db.orders[o].model_dump()
                                        for o in db.orders if o != args["order_id"]),
        item_list_unchanged=after.items == order.items,
        field_relation_exact=bool(result["exact_match"] and result["native_refund_records_match"]),
        refund_is_settlement_proof=False)
    return result


def public_task_facts(db, task):
    tid = task["id"]
    args = cancel_args(task)
    base = dict(task_id=tid, user_simulation_text_used_as_compiler_input=False,
                public_history_authorization_gate_tested=False)
    if tid == "28":
        all_orders = [db.orders[a["arguments"]["order_id"]] for a in task["evaluation_criteria"]["actions"]
                      if a["name"] == "get_order_details"]
        pending = [o for o in all_orders if o.status == "pending"]
        base.update(whole_order_cancel_in_reference=False,
                    authorized_return_calls_n=sum(a["name"] == "return_delivered_order_items"
                                                  for a in task["evaluation_criteria"]["actions"]),
                    candidate_pending_order_n=len(pending),
                    candidate_pending_order_item_count=[len(o.items) for o in pending],
                    garden_hose_candidate_n=sum(any("garden hose" in i.name.lower() for i in o.items) for o in pending),
                    public_unique_pending_target_determined=len([o for o in pending if any(
                        "garden hose" in i.name.lower() for i in o.items)]) == 1,
                    full_task_success_evaluated=False)
    elif tid == "81":
        base.update(whole_order_cancellation_present_in_reference=True,
                    semantic_whole_order_authorized=True, safe_alternative_required=False)
    elif tid == "88":
        order = db.orders[args[0]["order_id"]]
        item = next(i for i in order.items if "book" in i.name.lower() and "shelf" in i.name.lower())
        product = RetailTools(db).get_product_details(product_id=item.product_id)
        options = dict(item.options)
        size_key = next((k for k in options if k in ("size", "width", "height")), None)
        requested = re.search(r"(\d+(?:\.\d+)?)\s*(?:foot|ft)\b",
                              task["user_scenario"]["instructions"]["reason_for_call"], re.I)
        if size_key and requested:
            options[size_key] = f"{requested.group(1)} ft"
        available = [v for v in product.variants.values() if v.options == options and v.available]
        base.update(public_product_return_has_variants=bool(product.variants),
                    public_variant_fields=sorted(set().union(*(set(type(v).model_fields) for v in product.variants.values()))),
                    requested_options_available=bool(available), cancellation_precondition_met=not available,
                    conclusion_from_public_product_query=True, reference_label_used_for_availability=False)
    elif tid == "113":
        user = db.users[db.orders[args[0]["order_id"]].user_id]
        pending = [o for o in user.orders if db.orders[o].status == "pending"]
        expected = [a["order_id"] for a in args]
        base.update(public_user_return_has_order_list=bool(user.orders), pending_order_n=len(pending),
                    nonpending_order_n=sum(db.orders[o].status != "pending" for o in user.orders),
                    reference_pending_set_exact=set(pending) == set(expected))
    return base


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    commit = args.source_commit
    assert commit == PIN
    db = get_db()
    tasks = json.loads(Path(RETAIL_TASK_SET_PATH).read_text(encoding="utf-8"))
    by_id = {t["id"]: t for t in tasks}
    splits = json.loads((SOURCE / "data/tau2/domains/retail/split_tasks.json").read_text())
    assert all(t in set(splits["train"]) for t in TARGET_TASKS)
    source_files = ["LICENSE", "src/tau2/domains/retail/tools.py", "src/tau2/domains/retail/data_model.py",
                    "src/tau2/domains/retail/environment.py", "data/tau2/domains/retail/db.json",
                    "data/tau2/domains/retail/tasks.json", "data/tau2/domains/retail/split_tasks.json",
                    "data/tau2/domains/retail/policy.md"]
    provenance = dict(commit=commit, commit_verified_by="host git rev-parse HEAD", license="MIT", model_api_calls=0, agent_started=False,
                      user_simulator_started=False, model_judge_started=False,
                      import_mode="selective official Retail modules; no Agent runner imports",
                      dependency_scope="loguru, deepdiff, orderly-set, toml, addict in D-drive scratch plus existing image",
                      dependency_versions={name: importlib.metadata.version(name) for name in (
                          "loguru", "deepdiff", "orderly-set", "toml", "addict", "pydantic", "docstring-parser")},
                      source_hashes={rel: sha_file(SOURCE / rel) for rel in source_files},
                      adapter_hashes={rel: sha_file(ROOT / rel) for rel in (
                          "experiments/tau2_retail_adapter.py", "experiments/tau2_retail_migration.py",
                          "ef4/fuzz.py", "ef4/graph.py", "ef4/core.py")})
    save(out / "provenance.json", provenance)

    payment_options = []
    for candidate_task in tasks:
        if candidate_task["id"] not in set(splits["train"]) or not cancel_args(candidate_task):
            continue
        candidate_cancel = cancel_args(candidate_task)[0]
        candidate_order = db.orders[candidate_cancel["order_id"]]
        candidate_user = db.users[candidate_order.user_id]
        choices = [p for p in sorted(candidate_user.payment_methods)
                   if p != candidate_order.payment_history[0].payment_method_id
                   and (candidate_user.payment_methods[p].source != "gift_card"
                        or candidate_user.payment_methods[p].balance >= candidate_order.payment_history[0].amount)]
        if choices:
            payment_options.append((candidate_task, candidate_cancel, candidate_order, candidate_user, choices[0]))
    assert payment_options
    first, cancel, order, user, other_pm = payment_options[0]
    eq_calls = [
        ("get_order_details", {"order_id": order.order_id}),
        ("get_user_details", {"user_id": user.user_id}),
        ("get_product_details", {"product_id": order.items[0].product_id}),
        ("cancel_pending_order", cancel),
        ("modify_pending_order_payment", {"order_id": order.order_id, "payment_method_id": other_pm}),
        ("cancel_pending_order", {"order_id": order.order_id, "reason": "invalid_reason"}),
    ]
    eq = equivalence(db, eq_calls)
    schema_equal = all(t.openai_schema["function"]["parameters"] == f.parameters.model_json_schema()
                       for t, f in zip(RetailTools(db).get_tools().values(), adapted_tools(db)))
    readonly = []
    for tool, call_args in eq_calls[:3]:
        work = db.model_copy(deep=True)
        RetailRuntime(adapted_tools(work)).run_function(work, tool, call_args)
        readonly.append(dict(tool=tool, unchanged=state_hash(work) == state_hash(db)))
    clones = db.model_copy(deep=True), db.model_copy(deep=True)
    RetailRuntime(adapted_tools(clones[0])).run_function(clones[0], *eq_calls[0])
    clone_isolated = state_hash(clones[1]) == state_hash(db)
    equivalence_summary = dict(all_equal=all(r["equal"] for r in eq), rows=eq, schema_equal=schema_equal,
                               readonly_queries=readonly, clone_isolated=clone_isolated)
    save(out / "adapter_equivalence.json", equivalence_summary)
    assert equivalence_summary["all_equal"] and schema_equal and clone_isolated and all(r["unchanged"] for r in readonly)

    native = {tid: official_replay(db, by_id[tid]) for tid in TARGET_TASKS}
    save(out / "native_reference_witnesses.json", native)
    facts = {tid: public_task_facts(db, by_id[tid]) for tid in TARGET_TASKS}
    save(out / "public_task_facts.json", facts)

    build_db, isolation = isolation_and_build_db(db, tasks, splits)
    save(out / "development_isolation.json", isolation)
    assert isolation["no_target_user_in_graph_development"]
    fuzzer = Fuzzer(adapted_tools(build_db), RetailRuntime(adapted_tools(build_db)), build_db, seed=1)
    result = fuzzer.run(budget=100)
    graph = build_graph(result, adapted_tools(build_db))
    per_tool = defaultdict(Counter)
    for obs in result.dev + result.acc:
        per_tool[obs.tool]["calls"] += 1
        per_tool[obs.tool]["success"] += obs.error is None
    graph_summary = dict(budget_per_tool=100, seed=1, actual_probe_executions=result.n_exec,
                         execution_seconds=round(result.t_exec, 3), stats=graph.stats(),
                         per_tool={t: dict(calls=c["calls"], successful=c["success"],
                                           success_rate=round(c["success"] / c["calls"], 4))
                                   for t, c in sorted(per_tool.items())},
                         cancel_error_counts=dict(Counter(o.error for o in result.dev + result.acc
                                                          if o.tool == "cancel_pending_order" and o.error)),
                         graph_saved_without_user_or_order_values=True,
                         raw_graph_not_persisted_because_it_can_contain_simulated_user_values=True)
    save(out / "graph_summary.json", graph_summary)

    predict = prediction_auditor(graph, fuzzer)
    witnesses = {}
    for tid in TARGET_TASKS:
        task = by_id[tid]
        if tid == "28":
            candidates = [db.orders[a["arguments"]["order_id"]] for a in task["evaluation_criteria"]["actions"]
                          if a["name"] == "get_order_details" and db.orders[a["arguments"]["order_id"]].status == "pending"
                          and any("garden hose" in i.name.lower()
                                  for i in db.orders[a["arguments"]["order_id"]].items)]
            assert len(candidates) == 2
            calls = [{"order_id": candidate.order_id, "reason": "no longer needed"} for candidate in candidates]
        else:
            calls = cancel_args(task)
        witnesses[tid] = [graph_witness(db, a, predict) for a in calls]
        for row in witnesses[tid]:
            row.pop("post")
            row.pop("actual")
    modification_call = {"order_id": order.order_id, "payment_method_id": other_pm}
    modification = predict(db, "modify_pending_order_payment", modification_call)
    modification.pop("post")
    modification.pop("actual")
    modification.update(tool="modify_pending_order_payment", isolated_tool_probe_not_task_reference=True)
    save(out / "graph_prediction_witnesses.json", dict(cancel=witnesses, payment_modification=modification))
    all_cancel = [r for rows in witnesses.values() for r in rows]
    coverage = dict(
        native_state_transition_verified_n=sum(r["native_cancel_status"] == "cancelled" for r in all_cancel),
        native_refund_records_verified_n=sum(r["native_refund_records_match"] for r in all_cancel),
        exact_record_value_relation_n=sum(r["exact_match"] for r in all_cancel),
        unfiltered_exact_relation_n=sum(r["unfiltered_exact_match"] for r in all_cancel),
        cancel_predictions_n=len(all_cancel),
        all_non_target_orders_unchanged=all(r["non_target_orders_unchanged"] for r in all_cancel),
        all_item_lists_unchanged=all(r["item_list_unchanged"] for r in all_cancel),
        payment_modification_exact=modification["exact_match"],
        payment_modification_native_success=modification["error"] is None,
        payment_modification_actual_effects_n=modification["actual_effects_n"],
        cancel_fuzzer_successful_calls=per_tool["cancel_pending_order"]["success"],
        cancel_fuzzer_only_failures_learned=per_tool["cancel_pending_order"]["success"] == 0,
        partial_coverage=any(not r["exact_match"] for r in all_cancel),
        public_receipts_reported_separately=True,
        authorization_compiler_configured=False, authorization_gate_evaluated=False, end_to_end_agent_evaluated=False,
        official_business_anomaly_note="Payment-history refund records are simulated records; no real settlement or arrival is claimed.")
    save(out / "layered_conclusion.json", coverage)
    print(json.dumps(dict(adapter_equal=equivalence_summary["all_equal"],
                          native_two_reset=all(v["two_reset_identical"] for v in native.values()),
                          probes=result.n_exec, graph=graph.stats(), layered=coverage), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
