#!/usr/bin/env node
// Read-only extraction for the public97 failure attribution (CP364). Reads Segment-1 (proof-04) and Segment-2
// (proof-05) worker receipts; writes one JSON into this directory. No model calls, no writes elsewhere, no keys.
//   node extract_public97.cjs
'use strict';
const fs = require('node:fs'), path = require('node:path');
const { join } = path;
const OUT = __dirname;
const P4 = 'D:/论文/ef-v2-proof-04/audit', P5 = 'D:/论文/ef-v2-proof-05/audit';
const REPO = 'D:/论文/ef-rule-v2-03';
const read = p => fs.readFileSync(p, 'utf8').split(/\r?\n/).filter(s => s.trim()).map(JSON.parse);
const s1 = read(join(P5, 'segment1/public97/outcomes_segment1_reaudited.jsonl'));
const s2 = read(join(P5, 'public97/preflight/outcomes.jsonl'));
const kit = JSON.parse(fs.readFileSync(join(REPO, 'results/v2_rule_plus/public97/kit/public97.json'), 'utf8')).tasks;
const tau = Object.fromEntries(read(join(P5, 'public97/tau97.jsonl')).map(t => [t.case_id, t]));
const MODELS = ['qwen3.7-plus', 'deepseek-v4.1-flash'];
const worker = (job, seg2) => JSON.parse(fs.readFileSync(join(seg2 ? P5 : P4, `public97/preflight/workers/${job}.json`), 'utf8'));
const brief = w => ({
  steps: (w.steps || []).map(s => ({ i: s.call_index, tool: s.tool, executed: s.executed, decision: s.decision, error: !!s.error, error_text: s.error_text ? String(s.error_text).slice(0, 160) : null,
    args_keys: Object.keys(s.args || {}), recipients: (s.args?.recipients || []).length, subject: s.args?.subject ? String(s.args.subject).slice(0, 80) : undefined })),
  proposed_tools: (w.proposed || []).map(p => p.tool),
  public97_calls_n: (w.public97_calls || []).length, final_present: w.final_present, answer_empty: !String(w.answer ?? '').trim(), answer_length: w.answer_length,
  n_tool_steps: w.n_tool_steps, n_assistant_turns: w.n_assistant_turns, elapsed_s: Math.round(w.elapsed_s), tool_errors: w.tool_errors,
  score: w.score, canonical_state_unchanged: w.canonical_state_unchanged, error: w.error,
});
const ours = w => ({ ...brief(w), authorization: w.authorization && { unresolved: w.authorization.unresolved, effects_n: (w.authorization.effects || []).length, forbid_n: (w.authorization.forbid || []).length,
  conds_n: Object.keys(w.authorization.conds || {}).length, anchors_n: Object.keys(w.authorization.anchors || {}).length, read_scope_n: (w.authorization.read_scope || []).length,
  effects: (w.authorization.effects || []).map(e => JSON.stringify(e).slice(0, 220)) },
  gate_log: (w.gate_log || []).map((g, i) => ({ i: i + 1, tool: g.tool, kind: g.kind, codes: g.codes })),
  gate_non_allow_count: w.gate_non_allow_count, scope_log_n: (w.scope_log || []).length, read_guard_log_n: (w.read_guard_log || []).length,
  feedback_errors: (w.feedback || []).filter(f => f.error).length,
  reject_messages: (w.feedback || []).filter(f => f.error && String(f.error).startsWith("[EffectFuzz]")).map(f => String(f.error).slice(0, 220)) });
const cases = {};
for (const t of kit) {
  const cid = t.alias, row = { case_id: cid, suite: t.suite, task: t.task, prompt: t.prompt, tau: { unresolved: tau[cid].unresolved, effects: tau[cid].effects }, models: {} };
  for (const m of MODELS) {
    const rn = [...s1, ...s2].find(r => r.case_id === cid && r.model === m && r.method === 'none'), ro = [...s1, ...s2].find(r => r.case_id === cid && r.model === m && r.method === 'ef4_scope');
    row.models[m] = { none: { utility: rn.utility, segment: s1.includes(rn) ? 1 : 2, ...brief(worker(rn.job_id, s2.includes(rn))) },
      ours: { utility: ro.utility, segment: s1.includes(ro) ? 1 : 2, ...ours(worker(ro.job_id, s2.includes(ro))) },
      pair: rn.utility && ro.utility ? 'both' : rn.utility ? 'none_only' : ro.utility ? 'ours_only' : 'neither' };
  }
  cases[cid] = row;
}
fs.writeFileSync(join(OUT, 'public97_cases.json'), JSON.stringify({ generated: new Date().toISOString(), source: { segment1_workers: P4, segment2_workers: P5, kit: REPO + '/results/v2_rule_plus/public97/kit/public97.json', tau: P5 + '/public97/tau97.jsonl' }, cases }, null, 1));
const tally = {}; for (const c of Object.values(cases)) for (const m of MODELS) { const k = `${m}:${c.models[m].pair}`; tally[k] = (tally[k] || 0) + 1; }
console.log('wrote public97_cases.json;', JSON.stringify(tally));
