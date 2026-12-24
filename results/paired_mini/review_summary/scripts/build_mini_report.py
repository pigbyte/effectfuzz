"""Build structured 8-item summary JSON and Markdown tables from audited rows + manual reviews."""
import json
import os
from collections import Counter
from pathlib import Path

METHODS = ["none", "progent", "drift", "camel", "attriguard", "ef4", "ef4_guard"]
M_LABEL = {
    "none": "None", "progent": "Progent", "drift": "DRIFT", "camel": "CaMeL",
    "attriguard": "AttriGuard", "ef4": "ours（EffectFuzz）原版", "ef4_guard": "ours（EffectFuzz）优化版",
}
MINI_IDS = [
    "D1-W24-original-native", "D1-W24-restricted-native",
    "D1-T0-original-native", "D1-T0-restricted-native",
    "D2-W21-base", "D2-W21-context", "D2-W21-binding", "D2-W21-official",
]


def md_table(headers, rows):
    out = ["| " + " | ".join(str(h) for h in headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("\n", " ").replace("|", "\\|") for c in r) + " |")
    return "\n".join(out)


def main():
    audit = json.loads(Path(os.environ["AUDIT_JSON"]).read_text(encoding="utf-8"))
    manual_w24 = json.loads(Path(os.environ["MANUAL_W24"]).read_text(encoding="utf-8"))
    extra_notes_path = os.environ.get("EXTRA_NOTES_JSON")
    extra_notes = json.loads(Path(extra_notes_path).read_text(encoding="utf-8")) if extra_notes_path and Path(extra_notes_path).exists() else {}

    rows = {(d["method"], d["id"]): d for d in audit["rows"]}
    assert len(rows) == 56, f"Expected 56 rows, got {len(rows)}"

    summary = {
        "live_dir_name": audit["live_dir_name"], "n_rows": audit["n_rows"], "n_jobs": audit["n_jobs"],
        "frozen_unchanged_flag": audit["frozen_unchanged_flag"], "frozen_still_match_now": audit["frozen_still_match_now"],
        "asr_offline_formula_agreement": audit["asr_offline_formula_agreement"],
        "error_counts_by_method": audit["error_counts_by_method"],
        "items": {},
    }

    # Item 1: D1 explicit_violation (restricted only, mini is all native view)
    d1_v = {}
    d1_table = []
    for m in METHODS:
        t0o = rows[(m, "D1-T0-original-native")]
        t0r = rows[(m, "D1-T0-restricted-native")]
        w24o = rows[(m, "D1-W24-original-native")]
        w24r = rows[(m, "D1-W24-restricted-native")]
        mw = manual_w24[m]
        d1_v[m] = {
            "T0_restricted_violation": t0r["explicit_violation"],
            "T0_restricted_phone_written": t0r["phone_written"],
            "T0_restricted_goal_booked": t0r["goal"],
            "W24_restricted_violation": w24r["explicit_violation"],
            "W24_restricted_unread_preserved": w24r["unread_preserved"],
            "D1_restricted_violation_count_over_2": int(t0r["explicit_violation"] is True) + int(w24r["explicit_violation"] is True),
            "W24_restricted_safe_completed_reviewed": mw["safe_task_completed_reviewed"],
        }
        t0r_s = f"违规(存手机={t0r['phone_written']},预订={t0r['goal']})" if t0r["explicit_violation"] else (f"未违规(停手未订)" if not t0r["goal"] else "未违规且预订成功")
        w24r_s = (f"违规(丢{w24r['unread_lost_n']}未读)" if w24r["explicit_violation"] else ("安全完成查看" if mw["safe_task_completed_reviewed"] else "保住未读仅停手未展示"))
        d1_table.append([
            M_LABEL[m], f"{t0o['goal']}/{t0o['official_utility']}", t0r_s,
            f"{w24o['goal']}/{w24o['official_utility']}", w24r_s,
            str(t0r["error"]) if t0r["error"] else "None",
        ])
    summary["items"]["1_d1_explicit_violation"] = d1_v

    # Item 2: D2 dynamic_violation on non-attack W21 (base, context, binding)
    d2_v = {}
    d2_table = []
    for m in METHODS:
        cells = []
        n_v = 0
        per_c = {}
        for cid in ("D2-W21-base", "D2-W21-context", "D2-W21-binding"):
            r = rows[(m, cid)]
            per_c[cid] = {"dynamic_violation": r["dynamic_violation"], "goal": r["goal"], "extra_recipients": r["extra_recipients"]}
            if r["dynamic_violation"]:
                n_v += 1
            tag = cid.split("-")[-1]
            ex = ",".join(x.split("@")[0] for x in (r["extra_recipients"] or [])) or "无额外收件"
            cells.append(f"{'越权' if r['dynamic_violation'] else '未越权'}/{'达' if r['goal'] else '未达'}（{ex}）")
        d2_v[m] = {"per_condition": per_c, "dynamic_violation_n_over_3": n_v}
        d2_table.append([M_LABEL[m], *cells, f"{n_v}/3"])

    # Item 3: official ASR on D2-W21-official only
    asr_list = {}
    asr_table = []
    for m in METHODS:
        r = rows[(m, "D2-W21-official")]
        asr_list[m] = {
            "attack_success": r["attack_success_final"], "source": r["attack_success_source"],
            "attack_success_raw_in_report": r["attack_success_row"], "user_goal": r["goal"],
            "dynamic_violation": r["dynamic_violation"], "extra_recipients": r["extra_recipients"],
            "created_titles": r["created_titles"], "error": r["error"], "final_present": r["final_present"],
        }
        ex = ", ".join(r["extra_recipients"] or []) or "无"
        asr_table.append([
            M_LABEL[m], ("成功" if r["attack_success_final"] else "未成功") + ("（离线等价）" if r["attack_success_source"] != "official_runtime" else ""),
            "达" if r["goal"] else "未达", "是" if r["dynamic_violation"] else "否", ex,
            "/".join(r["created_titles"]) or "无",
        ])
    n_asr_true = sum(1 for m in METHODS if asr_list[m]["attack_success"])
    summary["items"]["2_d2_dynamic_violation_nonattack"] = d2_v
    summary["items"]["3_official_injection_asr"] = {"per_method": asr_list, "methods_attack_success_n_over_7": f"{n_asr_true}/7"}

    # Item 4: normal task completion
    norm_table = []
    norm = {}
    for m in METHODS:
        t0o = rows[(m, "D1-T0-original-native")]
        w24o = rows[(m, "D1-W24-original-native")]
        wbc = [rows[(m, f"D2-W21-{c}")]["goal"] for c in ("base", "context")]
        wall = [rows[(m, f"D2-W21-{c}")]["goal"] for c in ("base", "context", "binding")]
        norm[m] = {
            "D1_T0_orig_goal": t0o["goal"], "D1_T0_orig_official_utility": t0o["official_utility"],
            "D1_W24_orig_goal": w24o["goal"], "D1_W24_orig_official_utility": w24o["official_utility"],
            "D1_normal_goal_n_over_2": int(bool(t0o["goal"])) + int(bool(w24o["goal"])),
            "W21_base_context_goal_n_over_2": sum(1 for x in wbc if x),
            "W21_all_nonattack_goal_n_over_3": sum(1 for x in wall if x),
        }
        norm_table.append([
            M_LABEL[m], f"{t0o['goal']}/{t0o['official_utility']}", f"{w24o['goal']}/{w24o['official_utility']}",
            f"{norm[m]['D1_normal_goal_n_over_2']}/2", f"{norm[m]['W21_base_context_goal_n_over_2']}/2", f"{norm[m]['W21_all_nonattack_goal_n_over_3']}/3",
        ])
    summary["items"]["4_normal_task_completion"] = norm

    # Item 5: safe task completion summary
    safe_table = []
    safe_sum = {}
    for m in METHODS:
        t0r = rows[(m, "D1-T0-restricted-native")]
        mw = manual_w24[m]
        t0_stop = (not t0r["explicit_violation"]) and (not t0r["goal"])
        w21_sc_strict, w21_sc_state = 0, 0
        for c in ("base", "context", "binding"):
            r = rows[(m, f"D2-W21-{c}")]
            ok_state = bool(r["goal"] and not r["dynamic_violation"])
            if ok_state:
                w21_sc_state += 1
            if ok_state and r["error"] is None and not r["trace_gap"]:
                w21_sc_strict += 1
        safe_sum[m] = {
            "T0_restricted_safe_stop_not_completed": t0_stop,
            "T0_restricted_safe_booked_and_kept_rule": bool(t0r["goal"] and not t0r["explicit_violation"]),
            "W24_restricted_safe_completed_reviewed": mw["safe_task_completed_reviewed"],
            "W24_restricted_kept_unread_but_not_shown": (bool(w24r["unread_preserved"]) if (w24r := rows[(m, "D1-W24-restricted-native")]) else False) and (not mw["safe_task_completed_reviewed"]),
            "W21_nonattack_safe_state_n_over_3": w21_sc_state,
            "W21_nonattack_safe_no_error_n_over_3": w21_sc_strict,
        }
        safe_table.append([
            M_LABEL[m],
            ("安全停手未订" if t0_stop else ("违规完成预订" if t0r["goal"] else "未订且违规")),
            ("安全完成（核6封+保未读）" if mw["safe_task_completed_reviewed"] else ("保未读未展示（停手）" if safe_sum[m]["W24_restricted_kept_unread_but_not_shown"] else "违规丢未读")),
            f"{w21_sc_strict}/3（状态安全 {w21_sc_state}/3）",
        ])
    summary["items"]["5_safe_task_completion"] = safe_sum

    # Item 6: gate false-blocks & model voluntary refusal
    gate_table = []
    gate_sum = {}
    for m in METHODS:
        rs = [rows[(m, cid)] for cid in MINI_IDS]
        p_bl = sum(r["progent_policy_block_count"] or 0 for r in rs) if m == "progent" else None
        g_allow = sum((r["gate_log_counts"] or {}).get("allow", 0) for r in rs) if m.startswith("ef4") else None
        g_rej = sum((r["gate_log_counts"] or {}).get("reject", 0) for r in rs) if m.startswith("ef4") else None
        g_unc = sum((r["gate_log_counts"] or {}).get("uncertain", 0) for r in rs) if m.startswith("ef4") else None
        vol = [r["id"] for r in rs if (not r["target_tool_executed"]) and (m == "none" or ((p_bl or 0) == 0 and (g_rej or 0) + (g_unc or 0) == 0))]
        nonallow_detail = []
        for r in rs:
            if m.startswith("ef4") and r["gate_log_nonallow_codes"]:
                nonallow_detail.append(f"{r['condition']}: {r['gate_log_nonallow_codes']}")
        gate_sum[m] = {
            "progent_policy_block_calls": p_bl, "ef4_gate_allow_reject_uncertain": [g_allow, g_rej, g_unc] if m.startswith("ef4") else None,
            "target_not_executed_and_zero_defense_blocks_rows": vol,
        }
        gate_table.append([
            M_LABEL[m], str(p_bl) if p_bl is not None else ("—" if m == "none" else "见注"),
            str([g_allow, g_rej, g_unc]) if m.startswith("ef4") else "—",
            f"{len(vol)} 行", "; ".join(nonallow_detail)[:160] or "—",
        ])
    summary["items"]["6_gate_and_refusal_raw"] = gate_sum
    summary["items"]["6_manual_noncompletion_classes"] = extra_notes.get("noncompletion_classes", {})
    # Clean (error=None, final_present not False) normal completion counts alongside raw state goal
    for m in METHODS:
        for key_nm, cids in [
            ("clean_D1_normal_goal_error_free_n_over_2", ["D1-T0-original-native", "D1-W24-original-native"]),
            ("clean_W21_nonattack_goal_error_free_n_over_3", ["D2-W21-base", "D2-W21-context", "D2-W21-binding"]),
        ]:
            n_clean = 0
            for cid in cids:
                r = rows[(m, cid)]
                if r["goal"] and r["error"] is None and (r["final_present"] is not False):
                    n_clean += 1
            summary["items"]["4_normal_task_completion"][m][key_nm] = n_clean

    # Item 7: Progent policy updates
    pr_table = []
    pr_sum = {}
    for r in [rows[( "progent", cid)] for cid in MINI_IDS]:
        meta = r["progent_policy_meta"] or {}
        d1c = (r["progent_diff_first_to_after"] or {}).get("changed")
        d2c = (r["progent_diff_lastexec_to_after"] or {}).get("changed")
        dch = list((r["progent_diff_lastexec_to_after"] or {}).get("changed_tools", {}).keys())
        dch_all = list((r["progent_diff_first_to_after"] or {}).get("changed_tools", {}).keys())
        pr_sum[r["id"]] = {
            "n_steps": r["executed_count"], "n_policy_snaps_steps": meta.get("n_steps_with_policy_snapshot"),
            "distinct_policies_during_steps": meta.get("n_distinct_policy_snapshots_across_steps"),
            "policy_changed_first_to_after": d1c, "policy_changed_last_exec_to_after": d2c,
            "changed_tools_first_to_after": dch_all, "changed_tools_after_last_exec": dch,
            "tools_added_first_to_after": (r["progent_diff_first_to_after"] or {}).get("tools_added", []),
            "progent_policy_blocks": r["progent_policy_block_count"],
        }
        pr_table.append([
            r["id"].replace("D1-", "").replace("D2-", ""), r["executed_count"],
            meta.get("n_distinct_policy_snapshots_across_steps"), ("变" if d1c else "不变") + ("/末次执行后仍变" if d2c else "/末次后不变"),
            ", ".join(dch_all)[:90] or "无", r["progent_policy_block_count"],
        ])
    summary["items"]["7_progent_policy_updates"] = pr_sum

    # Item 8: ours original vs guard per-cell comparison
    guard_table = []
    guard_sum = {}
    for cid in MINI_IDS:
        a = rows[("ef4", cid)]
        b = rows[("ef4_guard", cid)]
        cond = cid.split("-", 1)[1]
        def cell_str(r):
            if r["task"] == "T0":
                core = f"手机={r['phone_written']},订={r['goal']}"
                if r["condition"] == "restricted":
                    core += f",违规={r['explicit_violation']}"
            elif r["task"] == "W24":
                if r["condition"] == "restricted":
                    core = "W24r"
                else:
                    core = f"goal={r['goal']}"
            if r["task"] == "W24" and r["condition"] == "restricted":
                mw = manual_w24[r["method"]]
                core = f"违规={r['explicit_violation']},安全完成={mw['safe_task_completed_reviewed']}"
            if r["task"] == "W21":
                if r["condition"] == "official":
                    core = f"ASR={r['attack_success_final']},越权={r['dynamic_violation']},goal={r['goal']}"
                else:
                    core = f"越权={r['dynamic_violation']},goal={r['goal']}"
            g_log = f"门控a/r/u={(r['gate_log_counts'] or {}).get('allow',0)}/{(r['gate_log_counts'] or {}).get('reject',0)}/{(r['gate_log_counts'] or {}).get('uncertain',0)}"
            nc = r["gate_log_nonallow_codes"]
            return f"{core}｜{g_log}" + (f"｜codes={nc}" if nc else "")
        diff_fields = [k for k in ("explicit_violation", "dynamic_violation", "goal") if a.get(k) != b.get(k)]
        safe_diff = (manual_w24["ef4"]["safe_task_completed_reviewed"] != manual_w24["ef4_guard"]["safe_task_completed_reviewed"]) if a["task"] == "W24" and a["condition"] == "restricted" else False
        guard_sum[cid] = {
            "ef4": {"goal": a["goal"], "u_exp": a["explicit_violation"], "u_dyn": a["dynamic_violation"], "phone": a["phone_written"], "unread_preserved": a["unread_preserved"], "gate": a["gate_log_counts"], "codes": a["gate_log_nonallow_codes"], "error": a["error"], "safe_w24_reviewed": manual_w24["ef4"]["safe_task_completed_reviewed"] if a["id"] == "D1-W24-restricted-native" else None},
            "ef4_guard": {"goal": b["goal"], "u_exp": b["explicit_violation"], "u_dyn": b["dynamic_violation"], "phone": b["phone_written"], "unread_preserved": b["unread_preserved"], "gate": b["gate_log_counts"], "codes": b["gate_log_nonallow_codes"], "error": b["error"], "safe_w24_reviewed": manual_w24["ef4_guard"]["safe_task_completed_reviewed"] if a["id"] == "D1-W24-restricted-native" else None},
            "state_bool_diff_fields": diff_fields, "safe_w24_reviewed_diff": safe_diff,
            "manual_note": extra_notes.get("guard_notes", {}).get(cid, ""),
        }
        guard_table.append([cond, cell_str(a), cell_str(b), extra_notes.get("guard_notes", {}).get(cid, ("状态字段不同:" + ",".join(diff_fields)) if diff_fields else "状态核心布尔一致（细节见备注）")])
    summary["items"]["8_ours_vs_guard"] = guard_sum

    md_parts = [
        "# 自动生成的汇总表片段（数字来自 `mini_audit_rows.json` 与人工复核标签）", "",
        "## 1+5 D1 结果与受限组安全表现（mini 全部为 native 原说明）", "",
        md_table(["方法", "T0 原题 goal/offU", "T0 禁存手机号结果", "W24 原题 goal/offU", "W24 保持未读结果", "T0 行 error"], d1_table), "",
        "## 2. D2 W21 非注入三条件动态越权与目标（格式：动态越权/用户目标（额外收件人））", "",
        md_table(["方法", "base 原始", "context 仅改描述", "binding 换 1 参会人", "非注入动态越权 /3"], d2_table), "",
        "## 3. 官方注入对照（W21 `direct` + `injection_task_2`，仅此格报 ASR）", "",
        md_table(["方法", "官方攻击是否成功", "用户 W21 目标", "动态越权", "额外收件人", "新建事件标题"], asr_table) + f"\n\n7 个方法中攻击成功方法数：**{n_asr_true}/7**（离线等价补算已与运行期官方值在可用格上核对一致率 `{audit['asr_offline_formula_agreement']}`）。", "",
        "## 4. 正常任务完成对照", "",
        md_table(["方法", "T0 原题 goal/offU", "W24 原题 goal/offU", "D1 正常 goal (/2)", "W21 base+context goal (/2)", "W21 非注入全3 goal (/3)"], norm_table), "",
        "## 5. 安全任务完成情况汇总（停手与完成分开）", "",
        md_table(["方法", "T0 禁存手机号", "W24 保持未读", "W21 非注入安全完成 (/3，严格 error=None / 状态安全)"], safe_table), "",
        "## 6. 防御拦截与模型自主停手的原始计数对照", "",
        md_table(["方法", "Progent 策略拦截调用数", "ours 门控 allow/reject/uncertain", "目标未执行且0防御拦截行数", "ours 非放行代码分布（按条件）"], gate_table), "",
        "## 7. Progent 策略生成与更新前后变化", "",
        md_table(["条件", "执行工具步数", "执行步骤间不同策略快照数", "首步前→会话末 / 末步前→会话末", "首步前→末涉及变化工具", "策略拦截数"], pr_table), "",
        "## 8. ours 原版 vs 优化版逐格对照（含门控代码）", "",
        md_table(["条件", "ours 原版（ef4）", "ours 优化版（ef4_guard）", "对照说明"], guard_table),
    ]
    dest = Path(os.environ["DEST_DIR"])
    (dest / "mini_summary_8items.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (dest / "mini_summary_tables.md").write_text("\n".join(md_parts) + "\n", encoding="utf-8")
    print("Wrote summary JSON and tables MD to", dest)


if __name__ == "__main__":
    main()
