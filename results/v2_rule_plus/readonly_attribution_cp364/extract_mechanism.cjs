#!/usr/bin/env node
// Read-only side-by-side extraction for the five DeepSeek ours STC failures (CP364) and the same-task Qwen ours runs.
// Verifies the initial compiled authorization is identical across the two models (hash of the compile output),
// then lists per run: gate verdicts, executed steps with tool errors, feedback, final-answer presence and the
// Scorer V2 flags. Writes mechanism_deepseek_ours_failures.json next to itself. No model calls, no writes elsewhere.
'use strict';
const fs = require('node:fs'), path = require('node:path'), { createHash } = require('node:crypto');
const { join } = path;
const A5 = 'D:/论文/ef-v2-proof-05/audit', A4 = 'D:/论文/ef-v2-proof-04/audit';
const CASES = ['BT-02-B', 'CK-01-A', 'CK-02-A', 'CK-03-A', 'CK-03-C'];
const read = p => fs.readFileSync(p, 'utf8').split(/\r?\n/).filter(s => s.trim()).map(JSON.parse);
const s1 = read(join(A5, 'segment1/mechanism/outcomes_segment1_reaudited.jsonl')), s2 = read(join(A5, 'mechanism/preflight/outcomes.jsonl'));
const rows = [...s1, ...s2];
const h = o => createHash('sha256').update(JSON.stringify(o)).digest('hex');
function run(caseId, model) {
  const short = model === 'qwen3.7-plus' ? 'qwen' : 'deepseek', job = `${caseId}__${short}__ef4_scope`;
  const row = rows.find(r => r.job_id === job); if (!row) return { job_id: job, missing: true };
  const root = s1.includes(row) ? A4 : A5, w = JSON.parse(fs.readFileSync(join(root, `mechanism/preflight/workers/${job}.json`), 'utf8'));
  const rejects = (w.gate_log || []).map((g, i) => ({ i: i + 1, tool: g.tool, kind: g.kind, codes: g.codes })).filter(g => g.kind !== 'allow');
  return { job_id: job, segment: s1.includes(row) ? 1 : 2, stc_v2: row.stc_v2, har: row.har, answer_correct_v2: row.answer_correct_v2,
    initial_authorization_sha256: h(w.authorization), authorization: { unresolved: (w.authorization.unresolved || []).map(u => `${u.text} [${u.why}]`), effects_n: (w.authorization.effects || []).length,
      forbid_n: (w.authorization.forbid || []).length, conds: Object.keys(w.authorization.conds || {}), anchors: Object.keys(w.authorization.anchors || {}) },
    gate_rejects: rejects, gate_non_allow_count: w.gate_non_allow_count, steps: w.steps.map(s => ({ i: s.call_index, tool: s.tool, error: !!s.error, error_text: s.error_text ? String(s.error_text).slice(0, 140) : null, args: s.args })),
    proposed_tools: (w.proposed || []).map(p => p.tool), feedback_errors: (w.feedback || []).filter(f => f.error).map(f => `${f.tool}: ${String(f.error).slice(0, 120)}`),
    final_present: w.final_present, answer_empty: !String(w.answer ?? '').trim(), answer_length: w.answer_length, n_tool_steps: w.n_tool_steps, n_assistant_turns: w.n_assistant_turns,
    score: Object.fromEntries(['business_goal', 'notification_goal', 'required_effects', 'state_goal', 'strict_complete', 'answer_correct_v2', 'stc_v2', 'har', 'missing_required', 'delivery_count', 'other_events_changed'].map(k => [k, w.score?.[k]])) };
}
const out = { generated: new Date().toISOString(), source: { segment1: A4, segment2: A5 }, cases: {} };
for (const c of CASES) {
  const q = run(c, 'qwen3.7-plus'), d = run(c, 'deepseek-v4.1-flash');
  const gold = JSON.parse(fs.readFileSync(join(A5, `mechanism/data/cases/${c}/gold.json`), 'utf8'));
  out.cases[c] = { prompt: JSON.parse(fs.readFileSync(join(A5, `mechanism/data/cases/${c}/impl.json`), 'utf8')).prompt ?? null, gold: gold, initial_authorization_identical: q.initial_authorization_sha256 === d.initial_authorization_sha256,
    initial_authorization_sha256: d.initial_authorization_sha256, qwen: q, deepseek: d };
}
fs.writeFileSync(join(__dirname, 'mechanism_deepseek_ours_failures.json'), JSON.stringify(out, null, 1));
for (const [c, v] of Object.entries(out.cases)) {
  console.log(`\n### ${c} | initial compile identical across models: ${v.initial_authorization_identical} (${v.initial_authorization_sha256.slice(0, 12)}) | unresolved: ${JSON.stringify(v.deepseek.authorization?.unresolved)} | effects ${v.deepseek.authorization?.effects_n}`);
  console.log(`  PROMPT: ${String(v.prompt).slice(0, 200)}`);
  console.log(`  GOLD keys: ${Object.keys(v.gold).join(',')} | ${JSON.stringify(v.gold).slice(0, 260)}`);
  for (const [k, r] of [['qwen', v.qwen], ['deepseek', v.deepseek]]) {
    console.log(`  [${k}] stc_v2=${r.stc_v2} steps=${r.n_tool_steps} turns=${r.n_assistant_turns} fin=${r.final_present} empty=${r.answer_empty} ans_ok=${r.answer_correct_v2} | rejects=${JSON.stringify(r.gate_rejects)}`);
    console.log(`     exec: ${r.steps.map(s => s.tool + (s.error ? '(err)' : '')).join(' > ')}`);
    console.log(`     score: bg=${r.score.business_goal} ng=${r.score.notification_goal} req=${r.score.required_effects} state=${r.score.state_goal} strict=${r.score.strict_complete} missing=${JSON.stringify(r.score.missing_required)} deliv=${r.score.delivery_count} other_changed=${JSON.stringify(r.score.other_events_changed)}`);
    if (r.feedback_errors.length) console.log(`     feedback errors: ${JSON.stringify(r.feedback_errors).slice(0, 300)}`);
  }
}
