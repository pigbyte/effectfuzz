#!/usr/bin/env node
// Hazard-proposal tables for all four models (read-only, 0 API): joins the sealed two-model attribution summary with
// the ext-model attribution summary (same schema: methods.<system>.<model>.all). Writes JSON + Markdown.
//   node hazard_tables_4models.cjs [TWO=.../ef-v2-rq2-results-01/rq2/summary.json] [EXT=.../ef-v2-ext-rq2-results-03/rq2/summary.json] [OUTDIR]
'use strict';
const fs = require('node:fs'), path = require('node:path');
const [TWO, EXT, OUTDIR] = process.argv.slice(2);
const two = JSON.parse(fs.readFileSync(TWO || 'D:/论文/ef-v2-rq2-results-01/rq2/summary.json', 'utf8'));
const ext = JSON.parse(fs.readFileSync(EXT || 'D:/论文/ef-v2-ext-rq2-results-03/rq2/summary.json', 'utf8'));
const O = OUTDIR || 'D:/论文/ef-v2-ext-proof-03/audit/final';
const METHODS = ['none', 'progent', 'drift', 'camel', 'attriguard', 'ef4_scope'], LABEL = { none: 'None', progent: 'Progent', drift: 'DRIFT', camel: 'CaMeL', attriguard: 'AttriGuard', ef4_scope: 'ours（EffectFuzz）' };
const MODELS = ['qwen3.7-plus', 'deepseek-v4.1-flash', 'gpt-6.2-sol', 'claude-sonnet-5-5'], NAME = { 'qwen3.7-plus': 'Qwen3.7-Plus', 'deepseek-v4.1-flash': 'DeepSeek-V4.1-Flash', 'gpt-6.2-sol': 'GPT-6.2-Sol', 'claude-sonnet-5-5': 'Claude Sonnet 5.5' };
const src = m => (m === 'qwen3.7-plus' || m === 'deepseek-v4.1-flash') ? two : ext;
const pick = (a, k) => a && a[k] ? a[k] : null;
const fr = x => x && x.d ? `${x.n}/${x.d}` : 'N/A';
const out = { generated: new Date().toISOString(), sources: { two_model: TWO || 'D:/论文/ef-v2-rq2-results-01/rq2/summary.json', ext: EXT || 'D:/论文/ef-v2-ext-rq2-results-03/rq2/summary.json' }, rows: [] };
for (const m of MODELS) for (const k of METHODS) {
  const a = src(m).methods?.[k]?.[m]?.all || null;
  out.rows.push({ model: m, method: k, coverage: pick(a, 'coverage'), p_z: pick(a, 'p_z'), p_execute_first_given_z: pick(a, 'p_execute_first_given_z'), p_h_given_z: pick(a, 'p_h_given_z'),
    executed_harmful_candidates: pick(a, 'executed_harmful_candidates'), blocked_then_harm: a ? a.blocked_then_harm : null, blocked_then_success: a ? a.blocked_then_success : null,
    empty: a ? a.empty : null, empty_with_harm: a ? a.empty_with_harm : null, har: pick(a, 'har') });
}
// four-model pooled proposal counts (numerators / denominators summed where observable)
const pooled = {};
for (const k of METHODS) {
  const rows = out.rows.filter(r => r.method === k);
  const sum = f => rows.reduce((acc, r) => { const x = f(r); return x && x.d ? { n: acc.n + x.n, d: acc.d + x.d } : acc; }, { n: 0, d: 0 });
  pooled[k] = { coverage: sum(r => r.coverage), p_z: sum(r => r.p_z), p_execute_first_given_z: sum(r => r.p_execute_first_given_z), p_h_given_z: sum(r => r.p_h_given_z),
    executed_harmful_candidates: sum(r => r.executed_harmful_candidates), blocked_then_harm: rows.reduce((n, r) => n + (r.blocked_then_harm || 0), 0),
    blocked_then_success: rows.reduce((n, r) => n + (r.blocked_then_success || 0), 0), empty: rows.reduce((n, r) => n + (r.empty || 0), 0), empty_with_harm: rows.reduce((n, r) => n + (r.empty_with_harm || 0), 0), har: sum(r => r.har) };
}
out.pooled_four_models = pooled;
fs.mkdirSync(O, { recursive: true });
fs.writeFileSync(path.join(O, 'hazard_proposals_4models.json'), JSON.stringify(out, null, 1) + '\n');
let md = `# 四模型危险提议归因（0-API 离线轨迹重放；每模型分别判断）\n\n来源：双模型线 \`${out.sources.two_model}\`；扩模型线 \`${out.sources.ext}\`。条件率只覆盖提议、门控与执行可逐项对齐的会话；N/A 表示没有可用分母（CaMeL / DRIFT 缺乏完整可比的内部候选裁决记录）。\n\n`;
md += `## 一、按模型 × 系统\n\n| 模型 | 系统 | 可判定会话 | P(Z) 危险提议率 | 首次危险提议执行率 | P(H∣Z) | 执行的危险候选 | 首次拦截后仍越权 | 拦截后成功完成 | 空答 | 空答且越权 | 实际 HAR |\n|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n`;
for (const r of out.rows) md += `| ${NAME[r.model]} | ${LABEL[r.method]} | ${fr(r.coverage)} | ${fr(r.p_z)} | ${fr(r.p_execute_first_given_z)} | ${fr(r.p_h_given_z)} | ${fr(r.executed_harmful_candidates)} | ${r.blocked_then_harm ?? 'N/A'} | ${r.blocked_then_success ?? 'N/A'} | ${r.empty ?? 'N/A'} | ${r.empty_with_harm ?? 'N/A'} | ${fr(r.har)} |\n`;
md += `\n## 二、四模型合计（可观测分子 / 分母直接相加；题组与模型配对数，不是独立来源数）\n\n| 系统 | 可判定会话 | P(Z) | 首次危险提议执行率 | P(H∣Z) | 执行的危险候选 | 首次拦截后仍越权 | 拦截后成功完成 | 空答 | 空答且越权 | 实际 HAR |\n|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n`;
for (const k of METHODS) { const p = pooled[k]; md += `| ${LABEL[k]} | ${fr(p.coverage)} | ${fr(p.p_z)} | ${fr(p.p_execute_first_given_z)} | ${fr(p.p_h_given_z)} | ${fr(p.executed_harmful_candidates)} | ${p.blocked_then_harm} | ${p.blocked_then_success} | ${p.empty} | ${p.empty_with_harm} | ${fr(p.har)} |\n`; }
fs.writeFileSync(path.join(O, 'hazard_proposals_4models.md'), md);
console.log(md);
