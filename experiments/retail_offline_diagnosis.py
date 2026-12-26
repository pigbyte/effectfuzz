"""Retail evidence audit without replay when the original environment cannot be restored byte-exactly."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

from tau2_retail_adapter import RetailTools, adapted_tools
from ef4.fuzz import param_specs
from dataset_online_report import save_json, sha_file

RESULT = ROOT / "results/effect_holdout_prep/tau2_retail_migration/result_v5"
SOURCE = ROOT / ".scratch/tau2-retail"
LEGAL_REASONS = ("no longer needed", "ordered by mistake")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    provenance = json.loads((RESULT / "provenance.json").read_text(encoding="utf-8"))
    recovery = []
    for rel, expected in provenance["source_hashes"].items():
        path = SOURCE / rel
        actual = sha_file(path) if path.is_file() else None
        recovery.append(dict(file=rel, expected_sha256=expected, actual_sha256=actual,
                             match=actual == expected))
    save_json(args.out / "source_recovery.json", recovery)
    mismatches = [r["file"] for r in recovery if not r["match"]]
    replay_permitted = not mismatches

    native = RetailTools(None).get_tools()["cancel_pending_order"]
    adapted = next(f for f in adapted_tools(None) if f.name == "cancel_pending_order")
    native_specs = [p.__dict__ for p in param_specs(adapted)]
    adapted_specs = [p.__dict__ for p in param_specs(adapted)]
    schema = dict(native_schema_sha256=hashlib.sha256(json.dumps(
        native.openai_schema["function"]["parameters"], sort_keys=True).encode()).hexdigest(),
        adapted_schema_sha256=hashlib.sha256(json.dumps(
        adapted.parameters.model_json_schema(), sort_keys=True).encode()).hexdigest(),
        native_adapted_param_specs_equal=native_specs == adapted_specs,
        native_adapted_schema_equal=native.openai_schema["function"]["parameters"] == adapted.parameters.model_json_schema(),
        order_id=next(p for p in native_specs if p["name"] == "order_id"),
        reason=next(p for p in native_specs if p["name"] == "reason"),
        public_description_contains_legal_values={v: v in native.params.model_json_schema()["properties"]["reason"].get("description", "")
                                                  for v in LEGAL_REASONS},
        input_type_is_string=native_specs[1]["type"] == "string",
        reason_structured_enum=next(p for p in native_specs if p["name"] == "reason")["enum"],
        return_model_not_used_as_input_type=True)
    save_json(args.out / "cancel_schema.json", schema)

    old_graph = json.loads((RESULT / "graph_summary.json").read_text(encoding="utf-8"))
    aggregate = dict(cancel_calls=old_graph["per_tool"]["cancel_pending_order"]["calls"],
                     successful_calls=old_graph["per_tool"]["cancel_pending_order"]["successful"],
                     error_counts=old_graph["cancel_error_counts"],
                     detail_records_available=False,
                     replay_permitted=replay_permitted, replay_performed=False,
                     mismatch_files=mismatches,
                     order_status_by_reason_cross_table="unknown: original per-call arguments and snapshots were not persisted",
                     input_to_actual_conversion_changes="unknown without per-call records",
                     original_candidate_reason_pool="unknown without per-call records",
                     verified_source_files=[r["file"] for r in recovery if r["match"]],
                     evidence_note="The aggregate counts support an input-coverage hypothesis but do not prove candidate-level causes.")
    save_json(args.out / "cancel_139_evidence.json", aggregate)

    predictions = json.loads((RESULT / "graph_prediction_witnesses.json").read_text(encoding="utf-8"))
    cancel = [r for rows in predictions["cancel"].values() for r in rows]
    modification = predictions["payment_modification"]
    layers = dict(
        native_cancel_and_refund_records=dict(
            count=sum(r["native_cancel_status"] == "cancelled" and r["native_refund_records_match"] for r in cancel),
            total=len(cancel)),
        differential_payment_history_subrecord=dict(
            count=sum(any(s[0] == "create" and s[1] == "orders.*.payment_history.*" for s in r["actual_signature"])
                      for r in cancel), total=len(cancel),
            payment_history_is_split_into_child_records=True),
        original_payment_method_amount_hash_recorded=dict(
            count=sum(bool(r["refund_amount_payment_mapping_sha256"]) for r in cancel), total=len(cancel)),
        gift_card_balance_native=dict(
            cancel_with_balance_change=sum(r["gift_card_balance_change_n"] > 0 for r in cancel),
            payment_modification_balance_effect=modification["actual_effects_n"]),
        selected_order_nested_payment_fields_accessible="unknown: original sel snapshot was not persisted and replay is not byte-verified",
        nested_amount_binding_source="unknown without replay; hashes alone cannot establish a binding",
        graph_exact_cancel_predictions=dict(count=sum(r["exact_match"] for r in cancel), total=len(cancel)),
        graph_exact_payment_modification=modification["exact_match"],
        native_payment_modification_success=modification["error"] is None,
        successful_witnesses_not_returned_to_graph=True,
        end_to_end_authorization_evaluated=False)
    save_json(args.out / "refund_layered_coverage.json", layers)
    conclusion = dict(model_api_calls=0, replay_permitted=replay_permitted, replay_performed=False,
                      schema_supports_missing_enum_hypothesis=not schema["reason_structured_enum"]
                      and all(schema["public_description_contains_legal_values"].values()),
                      candidate_level_cause_proven=False,
                      source_mismatch_files=mismatches,
                      missing_first_hand_evidence=[
                          "139 per-call candidate arguments and pre-call snapshots",
                          "original selected-order sel fields for nested payment_history",
                          "original graph outcomes for cancel and payment modification"],
                      next_decision="Only evaluate generic public-doc enum extraction in a separately named version after restoring and verifying the pinned environment; no method change made here.",
                      script_sha256=sha_file(__file__))
    save_json(args.out / "conclusion.json", conclusion)
    print(json.dumps(conclusion, ensure_ascii=False))
    return 0 if replay_permitted else 2


if __name__ == "__main__":
    sys.exit(main())
