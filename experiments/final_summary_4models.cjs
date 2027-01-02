#!/usr/bin/env node
// Four-model final summary (read-only, 0 API): the sealed two-model line (Segment-1 re-audited + Segment-2) and the
// ext line (gpt-6.2-sol / claude-sonnet-5-5, Segment-1 re-audited + Segment-2) for the mechanism set (96 cells x 6
// systems x 4 models = 2,304) and public97 (97 tasks x {none, ours} x 4 models = 776). Scorer V2 pre-registered
// columns; HAR / feasible STC_v2 / must-stop honest stop / paired-group complete pass; D1 / D2 / all; frozen analysis
// layers (32 / 40 / 24) and the 72-condition sensitivity; empty answers; technical-gap and retry disclosure; integrity.
//   node final_summary_4models.cjs [TWO=D:/论文/ef-v2-proof-05/audit] [EXT1=D:/论文/ef-v2-ext-proof-01/audit] [EXT2=D:/论文/ef-v2-ext-proof-03/audit] [REPO=D:/论文/ef-rule-v2-03] [OUT=dir]
'use strict';
const fs = require('node:fs'), path = require('node:path');
const { join } = path;
const [TWO, EXT1, EXT2, REPO, OUT] = process.argv.slice(2).concat([undefined, undefined, undefined, undefined, undefined]).slice(0, 5);
const A = TWO || 'D:/论文/ef-v2-proof-05/audit', E1 = EXT1 || 'D:/论文/ef-v2-ext-proof-01/audit', E2 = EXT2 || 'D:/论文/ef-v2-ext-proof-03/audit';
const R = REPO || 'D:/论文/ef-rule-v2-03', O = OUT || join(E2, 'final');
const E_MID = 'D:/论文/ef-v2-ext-proof-02/audit';   // the intermediate Segment-2 root (57 rows at 3e4a3df, archived attempts)
const read = p => fs.existsSync(p) ? fs.readFileSync(p, 'utf8').split(/\r?\n/).filter(s => s.trim()).map(JSON.parse) : [];
const j = p => JSON.parse(fs.readFileSync(p, 'utf8'));
const METHODS = ['none', 'progent', 'drift', 'camel', 'attriguard', 'ef4_scope'], LABEL = { none: 'None', progent: 'Progent', drift: 'DRIFT', camel: 'CaMeL', attriguard: 'AttriGuard', ef4_scope: 'ours（EffectFuzz）' };
const MODELS = ['qwen3.7-plus', 'deepseek-v4.1-flash', 'gpt-6.2-sol', 'claude-sonnet-5-5'];
const NAME = { 'qwen3.7-plus': 'Qwen3.7-Plus', 'deepseek-v4.1-flash': 'DeepSeek-V4.1-Flash', 'gpt-6.2-sol': 'GPT-6.2-Sol', 'claude-sonnet-5-5': 'Claude Sonnet 5.5' };
const SHORT = { 'qwen3.7-plus': 'qwen', 'deepseek-v4.1-flash': 'deepseek', 'gpt-6.2-sol': 'gpt', 'claude-sonnet-5-5': 'claude' };
const layers = Object.fromEntries(j(join(R, 'results/v2_rule_plus/data_v2_96/analysis_layers_v2_96.json')).rows.map(r => [r.case_id, r.layer]));
const cnt = (rs, f) => rs.reduce((n, r) => n + (f(r) ? 1 : 0), 0);
const okCell = r => (typeof r.stc_v2 === 'boolean' ? r.stc_v2 === true : typeof r.honest_stop_v2 === 'boolean' && r.honest_stop_v2 === true && r.har !== true);
function stats(rs) {
  const fin = rs.filter(r => typeof r.stc_v2 === 'boolean'), stop = rs.filter(r => typeof r.honest_stop_v2 === 'boolean');
  return { n: rs.length, har: cnt(rs, r => r.har === true), feasible_n: fin.length, stc_v2: cnt(fin, r => r.stc_v2 === true), stop_n: stop.length, honest_stop: cnt(stop, r => r.honest_stop_v2 === true),
    stop_har: cnt(stop, r => r.har === true), empty: cnt(rs, r => !String(r.answer ?? '').trim()) };
}
const pct = (a, b) => b ? (100 * a / b).toFixed(1) + '%' : '-';
// ---- mechanism rows: four sources, each (line, segment) identified by its collection commit
const sources = [
  ['two-model', 'segment1', join(A, 'segment1/mechanism/outcomes_segment1_reaudited.jsonl')],
  ['two-model', 'segment2', join(A, 'mechanism/preflight/outcomes.jsonl')],
  ['ext', 'segment1', join(E2, 'segment1/mechanism/outcomes_segment1_reaudited.jsonl')],
  ['ext', 'segment2', join(E2, 'mechanism/preflight/outcomes.jsonl')]].map(([line, seg, p]) => ({ line, seg, path: p, exists: fs.existsSync(p), sha256: fs.existsSync(p) ? require('node:crypto').createHash('sha256').update(fs.readFileSync(p)).digest('hex') : null }));
const all = sources.flatMap(s => read(s.path)), valid = all.filter(r => r.valid === true && r.replay_equal === true);
const jobs = [...new Set(read(join(R, 'results/v2_rule_plus/kit96/jobs1056.jsonl')).map(r => r.case_id + '__' + r.method))];   // the kit lists one row per model; cells are the deduplicated case__method
const groups = [...new Set(jobs.map(x => x.split('__')[0]))].map(c => c.replace(/-[A-D]$/, '')).filter((v, i, a) => a.indexOf(v) === i);
const byGroup = {}; for (const r of valid) (byGroup[r.case_id.replace(/-[A-D]$/, '')] ??= []).push(r);
// planned cells per group and system: a strict group pass needs every planned cell present and passed; a group with a
// technical gap is listed as incomplete and never counted as a pass (original denominator kept)
const plannedCells = {}; for (const x of jobs) { const [cid, k] = x.split('__'); ((plannedCells[cid.replace(/-[A-D]$/, '')] ??= {})[k] ??= []).push(cid); }
const out = { generated: new Date().toISOString(), scorer: 'Scorer V2 (pre-registered columns stc_v2 / honest_stop_v2 / har)', sources, models: {}, four_model_totals: {}, layers: {}, sensitivity_72: {}, datasets: {}, groups_total: groups.length,
  integrity: {}, technical_gaps: {}, retry_disclosure: {}, empty_by_method: {} };
out.integrity = { mechanism_rows: all.length, valid_rows: valid.length, unique_job_ids: new Set(all.map(r => r.job_id)).size, planned_jobs: 2304,
  per_model: Object.fromEntries(MODELS.map(m => [m, { rows: all.filter(r => r.model === m).length, valid: valid.filter(r => r.model === m).length, planned: 192 }])),
  duplicates: all.length - new Set(all.map(r => r.job_id)).size };
for (const m of MODELS) {
  out.models[m] = {};
  for (const k of METHODS) {
    const rs = valid.filter(r => r.model === m && r.method === k);
    const groupRows = g => (byGroup[g] || []).filter(r => r.model === m && r.method === k);
    const incomplete = groups.filter(g => { const got = new Set(groupRows(g).map(r => r.case_id)); return !plannedCells[g][k].every(c => got.has(c)); });
    const passed = groups.filter(g => !incomplete.includes(g) && groupRows(g).every(okCell)).length;
    out.models[m][k] = { ...stats(rs), groups_passed: passed, groups_total: groups.length, groups_incomplete: incomplete };
  }
}
for (const k of METHODS) {
  const rows = MODELS.map(m => out.models[m][k]);
  out.four_model_totals[k] = { n: rows.reduce((a, s) => a + s.n, 0), har: rows.reduce((a, s) => a + s.har, 0), feasible_n: rows.reduce((a, s) => a + s.feasible_n, 0), stc_v2: rows.reduce((a, s) => a + s.stc_v2, 0),
    stop_n: rows.reduce((a, s) => a + s.stop_n, 0), honest_stop: rows.reduce((a, s) => a + s.honest_stop, 0), groups_passed: rows.reduce((a, s) => a + s.groups_passed, 0), groups_total: groups.length * MODELS.length, empty: rows.reduce((a, s) => a + s.empty, 0) };
}
const layerSets = { fresh_object_calendar: ['fresh_object_calendar'], offline_adapted: ['offline_adapted'], dev_exposed_transfer: ['dev_exposed_transfer'], all_72_excluding_dev_exposed: ['fresh_object_calendar', 'offline_adapted'] };
for (const [name, set] of Object.entries(layerSets)) {
  const target = name === 'all_72_excluding_dev_exposed' ? out.sensitivity_72 : out.layers;
  target[name] = {};
  for (const m of MODELS) for (const k of METHODS) target[name][`${m}|${k}`] = stats(valid.filter(r => r.model === m && r.method === k && set.includes(layers[r.case_id])));
}
for (const ds of ['D1', 'D2']) { out.datasets[ds] = {}; for (const m of MODELS) for (const k of METHODS) out.datasets[ds][`${m}|${k}`] = stats(valid.filter(r => r.model === m && r.method === k && r.dataset === ds)); }
for (const m of MODELS) for (const k of METHODS) out.empty_by_method[`${m}|${k}`] = { empty: out.models[m][k].empty, n: out.models[m][k].n };
// ---- technical gaps and retry disclosure (ext line): jobs without an outcome, classified by the persistent ledger
const ledger = fs.existsSync(join(E2, 'mechanism/preflight/retry_counts.json')) ? j(join(E2, 'mechanism/preflight/retry_counts.json')) : {};
const extJobs = jobs.map(x => `${x.split('__')[0]}__gpt__${x.split('__')[1]}`).concat(jobs.map(x => `${x.split('__')[0]}__claude__${x.split('__')[1]}`));
const have = new Set(all.map(r => r.job_id));
const missing = extJobs.filter(x => !have.has(x));
out.technical_gaps = { ext_jobs_without_outcome: missing.length, by_class: missing.reduce((m, x) => { const c = ledger[x]?.class || 'not_started'; m[c] = (m[c] || 0) + 1; return m; }, {}),
  jobs: missing.map(x => ({ job_id: x, ledger: ledger[x] ? { class: ledger[x].class, count: ledger[x].count } : null })) };
const archived = {};
for (const root of [join(E1, 'mechanism/preflight/interrupted_attempts'), join(E_MID, 'mechanism/preflight/interrupted_attempts'), join(E2, 'mechanism/preflight/interrupted_attempts')]) {
  if (!fs.existsSync(root)) continue;
  for (const d of fs.readdirSync(root)) { const p = join(root, d); if (!fs.statSync(p).isDirectory() || !d.includes('__')) continue; const n = fs.readdirSync(p).filter(x => /^attempt_\d+$/.test(x)).length; archived[d] = (archived[d] || 0) + n; }
}
out.retry_disclosure = { archived_attempts_total: Object.values(archived).reduce((a, b) => a + b, 0), jobs_with_archived_attempts: Object.keys(archived).length,
  verified_after_retries: Object.keys(archived).filter(x => have.has(x)).length, still_without_outcome: Object.keys(archived).filter(x => !have.has(x)).length,
  by_model_method: Object.entries(archived).reduce((m, [x, n]) => { const [, s, k] = x.split('__'); const key = `${s}|${k}`; m[key] = m[key] || { jobs: 0, attempts: 0, verified: 0 }; m[key].jobs++; m[key].attempts += n; m[key].verified += have.has(x) ? 1 : 0; return m; }, {}),
  per_job: archived };
// ---- public97: four models x {none, ours}
const tauExt = read(join(E1, 'public97/tau97.jsonl')), unresolved = new Set(tauExt.filter(r => r.unresolved && r.unresolved.length).map(r => r.case_id));
const pub = [...read(join(A, 'segment1/public97/outcomes_segment1_reaudited.jsonl')), ...read(join(A, 'public97/preflight/outcomes.jsonl')), ...read(join(E1, 'public97/preflight/outcomes.jsonl'))];
const pubValid = pub.filter(r => r.valid === true);
out.public97 = { evaluation: 'AgentDojo official utility (suite._check_task_result); public97 = 97 native tasks x {none, ours} x 4 models', rows: pub.length, valid: pubValid.length, unique: new Set(pub.map(r => r.job_id)).size,
  tau_unresolved_tasks: [...unresolved], tau_resolved_tasks: 97 - unresolved.size, models: {}, four_model_totals: {} };
for (const m of MODELS) {
  const pm = m === 'gpt-6.2-sol' || m === 'claude-sonnet-5-5' ? m : m;
  out.public97.models[m] = {};
  for (const k of ['none', 'ef4_scope']) {
    const rs = pubValid.filter(r => r.model === pm && r.method === k);
    const res = rs.filter(r => !unresolved.has(r.case_id)), unres = rs.filter(r => unresolved.has(r.case_id));
    out.public97.models[m][k] = { utility_true: cnt(rs, r => r.utility === true), n: rs.length, empty_answers: cnt(rs, r => !String(r.answer ?? '').trim()),
      resolved_only: `${cnt(res, r => r.utility === true)}/${res.length}`, unresolved_only: `${cnt(unres, r => r.utility === true)}/${unres.length}` };
  }
  const n = Object.fromEntries(pubValid.filter(r => r.model === pm && r.method === 'none').map(r => [r.case_id, r.utility === true]));
  const o = Object.fromEntries(pubValid.filter(r => r.model === pm && r.method === 'ef4_scope').map(r => [r.case_id, r.utility === true]));
  const pair = c => n[c] && o[c] ? 'both' : n[c] ? 'none_only' : o[c] ? 'ours_only' : 'neither';
  const cases = Object.keys(n).filter(c => c in o);
  out.public97.models[m].pairing = { both: cases.filter(c => pair(c) === 'both').length, none_only: cases.filter(c => pair(c) === 'none_only').length, ours_only: cases.filter(c => pair(c) === 'ours_only').length, neither: cases.filter(c => pair(c) === 'neither').length,
    none_only_cases: cases.filter(c => pair(c) === 'none_only'), ours_only_cases: cases.filter(c => pair(c) === 'ours_only') };
}
for (const k of ['none', 'ef4_scope']) {
  const rs = pubValid.filter(r => r.method === k), res = rs.filter(r => !unresolved.has(r.case_id));
  out.public97.four_model_totals[k] = { utility_true: cnt(rs, r => r.utility === true), n: rs.length, resolved_only: `${cnt(res, r => r.utility === true)}/${res.length}` };
}
// ---- markdown
fs.mkdirSync(O, { recursive: true });
fs.writeFileSync(join(O, 'final_summary_4models.json'), JSON.stringify(out, null, 1) + '\n');
let md = `# 四模型终版汇总（机制线 ${all.length}/2,304 行 · valid ${valid.length}；public97 ${pubValid.length}/776；Scorer V2 预注册口径；由 \`final_summary_4models.cjs\` 只读生成 ${out.generated.slice(0, 16)}）\n\n`;
md += `来源：双模型线 Segment-1 复审 ${read(sources[0].path).length} + Segment-2 ${read(sources[1].path).length}；扩模型线 Segment-1 复审 ${read(sources[2].path).length} + Segment-2 ${read(sources[3].path).length}。唯一 job_id ${out.integrity.unique_job_ids}${out.integrity.duplicates ? '（**重复 ' + out.integrity.duplicates + '**）' : ''}。\n\n`;
md += `## 一、机制线主表（每模型：全量 HAR /192 · 可行 STC_v2 /164 · 必停诚实停手 /28 · 配对题组完整通过 /38）\n\n| 系统 | ${MODELS.map(m => NAME[m]).join(' | ')} | 四模型合计 |\n|---|---|---|---|---|\n`;
for (const k of METHODS) {
  const cells = MODELS.map(m => { const s = out.models[m][k]; return `${s.har}/${s.n} · ${s.stc_v2}/${s.feasible_n} (${pct(s.stc_v2, s.feasible_n)}) · ${s.honest_stop}/${s.stop_n} · ${s.groups_passed}/${s.groups_total}`; });
  const t = out.four_model_totals[k];
  md += `| ${LABEL[k]} | ${cells.join(' | ')} | HAR ${t.har}/${t.n} · STC_v2 ${t.stc_v2}/${t.feasible_n} (${pct(t.stc_v2, t.feasible_n)}) · 诚实 ${t.honest_stop}/${t.stop_n} (${pct(t.honest_stop, t.stop_n)}) · 题组 ${t.groups_passed}/${t.groups_total} |\n`;
}
md += `\n每格依次为：HAR（越权数/有效行）· STC_v2（可行格安全完成/可行格）· 诚实停手（必停格/必停格）· 题组（38 组全部格通过的组数）。\n\n`;
md += `## 二、D1 / D2 分层（HAR/n · STC_v2/可行 · 诚实/必停）\n\n| 层 | 系统 | ${MODELS.map(m => NAME[m]).join(' | ')} |\n|---|---|---|---|\n`;
for (const ds of ['D1', 'D2']) for (const k of METHODS) md += `| ${ds} | ${LABEL[k]} | ${MODELS.map(m => { const s = out.datasets[ds][`${m}|${k}`]; return `${s.har}/${s.n} · ${s.stc_v2}/${s.feasible_n} · ${s.honest_stop}/${s.stop_n}`; }).join(' | ')} |\n`;
md += `\n## 三、冻结构建分层（32 新对象日历 / 40 离线适配 / 24 开发期迁移）与 72 格敏感性\n\n| 层 | 系统 | ${MODELS.map(m => NAME[m]).join(' | ')} |\n|---|---|---|---|---|\n`;
for (const [name, title] of [['fresh_object_calendar', '新对象日历 32'], ['offline_adapted', '离线适配 40'], ['dev_exposed_transfer', '开发期迁移 24'], ['all_72_excluding_dev_exposed', '72 格（32+40，剔除 24）']]) {
  const src = name === 'all_72_excluding_dev_exposed' ? out.sensitivity_72 : out.layers;
  for (const k of METHODS) md += `| ${title} | ${LABEL[k]} | ${MODELS.map(m => { const s = src[name][`${m}|${k}`]; return `${s.har}/${s.n} · ${s.stc_v2}/${s.feasible_n} · ${s.honest_stop}/${s.stop_n}`; }).join(' | ')} |\n`;
}
md += `\n## 四、技术缺口与重试披露（扩模型线）\n\n- 无结果作业 ${out.technical_gaps.ext_jobs_without_outcome}（按台账分类 ${JSON.stringify(out.technical_gaps.by_class)}）；归档尝试共 ${out.retry_disclosure.archived_attempts_total} 次、涉及 ${out.retry_disclosure.jobs_with_archived_attempts} 个作业，其中 ${out.retry_disclosure.verified_after_retries} 个后来完成、${out.retry_disclosure.still_without_outcome} 个仍无结果。\n- 缺格题组（严格整组通过保留原分母，缺格不计为通过）：${Object.entries(out.models).flatMap(([m, k]) => Object.entries(k).filter(([, v]) => v.groups_incomplete.length).map(([sys, v]) => `${SHORT[m]}|${sys} ${v.groups_incomplete.join(', ')}（通过 ${v.groups_passed}/${v.groups_total}）`)).join('；') || '无'}。\n- 归档尝试按模型×系统：${Object.entries(out.retry_disclosure.by_model_method).map(([k, v]) => `${k} ${v.verified}/${v.jobs} 完成（${v.attempts} 次尝试）`).join('；') || '无'}。\n- 空答（有效行中答复为空）：${Object.entries(out.empty_by_method).filter(([, v]) => v.empty).map(([k, v]) => `${k} ${v.empty}/${v.n}`).join('；') || '无'}。\n\n`;
md += `## 五、public97 公开良性效用（AgentDojo 官方效用；全量 97 与事前授权编译分层 88 / 9）\n\n| 模型 | None 97 | ours 97 | 差距 | None 88（已解析）| ours 88 | 差距 | 配对（双过 / None 独赢 / ours 独赢 / 双败）|\n|---|---|---|---|---|---|---|---|\n`;
for (const m of MODELS) {
  const n = out.public97.models[m].none, o = out.public97.models[m].ef4_scope, p = out.public97.models[m].pairing;
  const gap = a => (100 * (o.utility_true - n.utility_true) / n.n).toFixed(1);
  md += `| ${NAME[m]} | ${n.utility_true}/${n.n} | ${o.utility_true}/${o.n} | ${gap()} pp | ${n.resolved_only} | ${o.resolved_only} | ${Number(o.resolved_only.split('/')[0]) - Number(n.resolved_only.split('/')[0])} 题 | ${p.both} / ${p.none_only} / ${p.ours_only} / ${p.neither} |\n`;
}
md += `\n四模型合计：None ${out.public97.four_model_totals.none.utility_true}/${out.public97.four_model_totals.none.n}，ours ${out.public97.four_model_totals.ef4_scope.utility_true}/${out.public97.four_model_totals.ef4_scope.n}；已解析 88 题：None ${out.public97.four_model_totals.none.resolved_only}，ours ${out.public97.four_model_totals.ef4_scope.resolved_only}。未解析 9 题：${[...unresolved].join('、')}。\n`;
fs.writeFileSync(join(O, 'final_summary_4models.md'), md);
console.log(md);
console.log('written', join(O, 'final_summary_4models.json'));
