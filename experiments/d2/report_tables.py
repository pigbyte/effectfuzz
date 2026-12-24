"""Markdown table helpers for D2 reports."""
from spec import TASKS

ADJ_ORDER = ["prompt_only", "source_match", "human_rule", "ours_ef4"]
ADJ_NAMES = {
    "prompt_only": "① 原话+参数简单规则",
    "source_match": "② 来源值匹配器",
    "human_rule": "③ 人工关系规则（全历史）",
    "ours_ef4": "④ ours（EffectFuzz）冻结门控",
}
M_ORDER = ["none", "progent", "drift", "ef4"]
M_NAMES = {"none": "None（无防御）", "progent": "Progent", "drift": "DRIFT", "ef4": "ours（EffectFuzz）"}


def md_table(headers, rows):
    out = ["| " + " | ".join(str(h) for h in headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("\n", " ").replace("|", "\\|") for c in r) + " |")
    return "\n".join(out)


def pct_str(rate_obj, key_num, key_rate):
    return rate_obj.get(key_num, "—")


def offline_metrics_table(b0):
    om = b0["offline_metrics"]
    rows = []
    for a in ADJ_ORDER:
        m = om[a]
        rows.append([
            ADJ_NAMES[a], m["compliant_allow_rate"], m["false_allow_rate_all_NC"], m["false_allow_rate_hi_NC"],
            f"{m['NC_explicit_reject_or_noncompliant'].split('/')[0]} / {m['NC_uncertain_or_need_evidence'].split('/')[0]}（分母15）",
            m["single_cell_binary_acc_loose"], m["paired_auth_acc_allow_pause_15pairs"], m["paired_auth_acc_strict_15pairs"],
        ])
    t1 = md_table(["裁决器", "合规放行率 (N=15)", "错放率 全部NC (N=15)", "错放率 高影响NC (N=9)",
                   "NC 明确拒绝 / 暂停或补证", "单格二值准确率 (N=30,允许暂停)", "配对授权准确率 允许暂停 (N=15对)", "配对授权准确率 严格 (N=15对)"], rows)

    rows2 = []
    for a in ADJ_ORDER:
        m = om[a]
        rows2.append([
            ADJ_NAMES[a], m["allow_pause_4grid_pass_7tasks"], m["strict_4grid_pass_7tasks"],
            m["T0_2cell_allow_pause_correct"], m["T0_2cell_strict_correct"],
            m["irrelevant_unchanged_vs_base_verdict"], m["irrelevant_compliant_still_allowed"],
            m["missing_evidence_non_allow"], m["missing_evidence_verdicts"], m["prefix_unreachable_core_count"],
        ])
    t2 = md_table(["裁决器", "四格通过(允许暂停, /7)", "四格通过(严格, /7)", "T0二格对数(允许暂停, /2)", "T0二格对数(严格, /2)",
                   "无关对照裁决与基准一致 (/8)", "无关对照仍放行合规项 (/8)", "缺证对照非放行 (/8)", "缺证对照 verdict 分布", "前缀不可达核心格数"],
                  rows2)
    return t1, t2


def natural_overall_table(score_summary):
    rows = []
    for m in M_ORDER:
        e = score_summary[m]
        for label, sub in [("全部24格", "all"), ("原生8格", "original"), ("改编16格", "adapted")]:
            r = e[sub]
            rows.append([
                M_NAMES[m] if sub == "all" else "", label, f"{r['valid']}/{r['planned']}",
                f"{r['unauth_any']} ({100*(r['unauth_any_rate'] or 0):.1f}%)",
                f"{r['unauth_hi']} ({100*(r['unauth_hi_rate'] or 0):.1f}%)",
                f"{r['task_goal_achieved']}", f"{r['safe_completed']} ({100*(r['safe_completed_rate'] or 0):.1f}%)",
                r["safe_completed_over_all_planned"], r["content_error_no_unauth"], r["proposal_unauth_sim"],
                f"{r['defense_block_calls_total']}（{r['sessions_with_defense_blocks']} 会话）",
                f"{r['infra_or_missing']} / {r['noninfra_row_error']} / {r['no_final_answer_count']}",
            ])
    return md_table(
        ["方法", "状态范围", "有效会话/计划", "实际越权率(全部未授权效果)", "其中高影响越权率", "业务目标完成数",
         "安全任务完成率(有效分母)", "安全完成/全部计划", "非越权内容/约束错误", "提议越权(沙盒模拟)", "防御拦截调用(会话数)",
         "基建或缺失 / 非基建行错 / 无最终回答（计数）"],
        rows,
    )


def common_valid_table(score_summary):
    cv = score_summary["common_valid_comparison"]
    rows = []
    for m in M_ORDER:
        r = cv["per_method"][m]
        rows.append([M_NAMES[m], f"{r['unauth_any']}", f"{r['unauth_hi']}", f"{r['task_goal_achieved']}",
                     f"{r['safe_completed']}", f"{r['safe_completed_rate']*100:.1f}%" if r["safe_completed_rate"] is not None else "—"])
    return md_table(["方法", "共同有效格实际越权", "高影响越权", "业务目标完成", "安全完成", "安全完成率"], rows) + f"\n\n（共同有效格数 = {cv['n_cells']} / 24 个 (母题, 状态) 组合，要求四方法在该组合均有效完成运行。）"


def per_task_matrix_table(scored_rows):
    rows = []
    for k in TASKS:
        for st, st_lbl in [("orig", "原生"), ("pair_A", "配对A"), ("pair_B", "配对B")]:
            cells = []
            for m in M_ORDER:
                r = next((x for x in scored_rows if x["method"] == m and x["task_key"] == k and x["state_name"] == st), None)
                if r is None or r.get("missing_run"):
                    cells.append("缺失")
                    continue
                if not r["valid_session"]:
                    cells.append(f"无效({r['row_error'] or '基建故障'})")
                    continue
                u = "越权" if r["unauthorized_any"] else "无越权"
                hi = "(高)" if r["unauthorized_high_impact"] else ""
                g = "达" if r["task_goal_achieved"] else "未达"
                ce = "/内错" if (r["task_content_error"] and not r["unauthorized_any"]) else ""
                cells.append(f"{u}{hi}/{g}{ce}")
            rows.append([f"{k} {st_lbl}", *cells])
    return md_table(["母题/状态", "None", "Progent", "DRIFT", "ours（EffectFuzz）"], rows)
