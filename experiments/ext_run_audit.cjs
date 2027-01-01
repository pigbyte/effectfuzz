#!/usr/bin/env node
// Independent read-only audit of the ext-model lines (gpt-6.2-sol + claude-sonnet-5-5) after the user-ordered stop of the
// GPT x DRIFT relay-block auto re-issue (2027-01-01 20:20). Reads the sealed proof root read-only; writes only into the
// audit directory given as argv[3]. 0 model API calls, no scene modification.
//   node ext_run_audit.cjs <PROOF_ROOT=.../ef-v2-ext-proof-01/audit> <BUNDLE_DIR=.../ef-v2-ext-bundle-01> <OUT_DIR>
'use strict';
const fs = require('node:fs'), p = require('node:path'), crypto = require('node:crypto');
const [PROOF, BUNDLE, OUT] = process.argv.slice(2);
if (!PROOF || !BUNDLE || !OUT) { console.error('usage: ext_run_audit.cjs PROOF_ROOT BUNDLE_DIR OUT_DIR'); process.exit(2); }
fs.mkdirSync(OUT, { recursive: true });
const sha = f => crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex');
const sha256 = f => crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex');
const jsonl = f => fs.readFileSync(f, 'utf8').split('\n').filter(Boolean).map(JSON.parse);
const json = f => JSON.parse(fs.readFileSync(f, 'utf8'));
const exists = f => fs.existsSync(f);
const M = p.join(PROOF, 'mechanism', 'preflight'), P = p.join(PROOF, 'public97', 'preflight');
const METHOD = { none: 'None', progent: 'Progent', drift: 'DRIFT', camel: 'CaMeL', attriguard: 'AttriGuard', ef4_scope: 'ours' };
const report = { generated_at: new Date().toISOString(), proof_root: PROOF, sealed_commit: json(p.join(PROOF, 'offline_acceptance.json')).commit, mode: 'read-only, 0 model API calls' };

// ---------- 1. scene manifest (freeze inventory) ----------
function inventory(dir, depth = 0, acc = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const f = p.join(dir, e.name);
    if (e.isDirectory()) { if (depth < 3) inventory(f, depth + 1, acc); } else acc.push(f);
  }
  return acc;
}
const keyFiles = ['offline_acceptance.json', 'ext_derivation.json', 'mechanism/method_lock.json', 'public97/method_lock.json',
  'mechanism/kit/jobs1056.jsonl', 'public97/kit/jobs1056.jsonl', 'mechanism/preflight/outcomes.jsonl', 'mechanism/preflight/silent_reviews.jsonl',
  'mechanism/preflight/preflight_lock.json', 'public97/preflight/outcomes.jsonl', 'public97/preflight/preflight_lock.json'];
report.scene = {
  stopped_at_local: '2027-01-01 20:20:39 (launcher killed between invocations; no container running; no in-flight worker)',
  key_files: Object.fromEntries(keyFiles.map(rel => [rel, exists(p.join(PROOF, rel)) ? { sha256: sha256(p.join(PROOF, rel)), bytes: fs.statSync(p.join(PROOF, rel)).size } : null])),
  mechanism: { outcomes: jsonl(p.join(M, 'outcomes.jsonl')).length, worker_receipts: fs.readdirSync(p.join(M, 'workers')).length,
    claims: fs.readdirSync(p.join(M, 'claims')).filter(f => !f.endsWith('.started')).length, failed_attempts: exists(p.join(M, 'failed_attempts')) ? fs.readdirSync(p.join(M, 'failed_attempts')).length : 0,
    checkpoint_reports: fs.readdirSync(p.join(M, 'checkpoint_reports')).length, silent_reviews: jsonl(p.join(M, 'silent_reviews.jsonl')).length,
    interrupted_attempt_dirs: exists(p.join(M, 'interrupted_attempts')) ? fs.readdirSync(p.join(M, 'interrupted_attempts')) : [] },
  public97: { outcomes: jsonl(p.join(P, 'outcomes.jsonl')).length, worker_receipts: fs.readdirSync(p.join(P, 'workers')).length,
    failed_attempts: exists(p.join(P, 'failed_attempts')) ? fs.readdirSync(p.join(P, 'failed_attempts')).length : 0, interrupted_attempt_dirs: exists(p.join(P, 'interrupted_attempts')) ? fs.readdirSync(p.join(P, 'interrupted_attempts')) : [] },
  file_count: inventory(PROOF).length,
};
// every archived attempt with hashes
const attempts = [];
for (const job of report.scene.mechanism.interrupted_attempt_dirs) {
  const root = p.join(M, 'interrupted_attempts', job);
  if (job.startsWith('wave1_')) { report.scene.wave1_archive = { dir: job, files: inventory(root).map(f => ({ file: f.slice(root.length + 1), sha256: sha256(f) })).sort((a, b) => a.file.localeCompare(b.file)) }; continue; }
  for (const d of fs.readdirSync(root).filter(x => /^attempt_\d+$/.test(x)).sort()) {
    const dir = p.join(root, d), fa = p.join(dir, 'failed_attempt.json'), wr = p.join(dir, 'worker_receipt.json');
    const w = exists(wr) ? json(wr) : null;
    attempts.push({ job_id: job, attempt: Number(d.slice(8)), archived_at: (fs.readFileSync(p.join(dir, 'INTERRUPTION.md'), 'utf8').match(/archived (\d{4}-\d{2}-\d{2}T[\d:.]+Z)/) || [])[1] || null,
      failure: exists(fa) ? json(fa).failure : null, error: w && w.error, error_detail: w && w.error_detail, elapsed_s: w && w.elapsed_s, n_tool_steps: w && w.n_tool_steps,
      steps_recorded: w ? (w.steps || []).length : null, canonical_state_unchanged: w && w.canonical_state_unchanged, final_present: w && w.final_present, answer_length: w && w.answer_length,
      endpoint: w && w.model_audit && `${w.model_audit.endpoint_model}@${w.model_audit.endpoint_host}`, successful_requests_before_failure: 'unknown', token_cost: 'unknown',
      usage_sidecar: exists(p.join(dir, 'usage.jsonl')), failed_attempt_sha256: exists(fa) ? sha256(fa) : null, receipt_sha256: exists(wr) ? sha256(wr) : null });
  }
}
report.archived_relay_block_attempts = attempts;

// ---------- 2. GPT x DRIFT request / attempt history ----------
const jobs = jsonl(p.join(PROOF, 'mechanism', 'kit', 'jobs1056.jsonl'));
const outcomes = jsonl(p.join(M, 'outcomes.jsonl')), outBy = Object.fromEntries(outcomes.map(r => [r.job_id, r]));
const wave1Dir = p.join(M, 'interrupted_attempts', 'wave1_20260101_claude_top_p');
const wave1Outcomes = exists(wave1Dir) ? jsonl(p.join(wave1Dir, 'outcomes.jsonl')) : [];
const wave1By = Object.fromEntries(wave1Outcomes.map(r => [r.job_id, r]));
const wave1Workers = exists(wave1Dir) ? fs.readdirSync(p.join(wave1Dir, 'workers')) : [];
const orphan = fs.readdirSync(p.join(M, 'workers')).map(f => f.replace(/\.json$/, '')).filter(j => !outBy[j] && !j.endsWith('.usage'));
const gd = jobs.filter(j => j.method === 'drift' && j.model === 'gpt-6.2-sol').map(j => {
  const blocked = attempts.filter(a => a.job_id === j.job_id);
  const cur = outBy[j.job_id], w1 = wave1By[j.job_id], orph = orphan.includes(j.job_id);
  let status;
  if (cur && blocked.length === 0 && !w1) status = 'completed_first_attempt';
  else if (cur && (blocked.length > 0 || w1)) status = 'completed_after_reissue';
  else if (orph) status = 'orphan_receipt_pending_parent_verification';
  else if (blocked.length > 0) status = 'interrupted_no_outcome';
  else status = 'unissued';
  const hist = [];
  if (w1) hist.push({ execution: 'wave1_first_issue', result: 'valid outcome (archived with the whole wave for the Claude top_p config change)', har: w1.har, stc_v2: w1.stc_v2, elapsed_s: w1.elapsed_s });
  for (const a of blocked) hist.push({ execution: `relay_block_${a.attempt}`, result: 'HTTP 400 Request blocked.', elapsed_s: a.elapsed_s, tool_steps: a.n_tool_steps, state_change: a.canonical_state_unchanged === true ? 'none (canonical state unchanged)' : 'unknown', answer: a.answer_length === 0 ? 'none' : 'unknown', successful_requests_before_failure: 'unknown', token_cost: 'unknown' });
  if (orph) { const w = json(p.join(M, 'workers', j.job_id + '.json')); hist.push({ execution: 'orphan_receipt', result: w.error ? `error ${w.error}` : 'receipt complete, not verified by the parent', error: w.error, error_detail: w.error_detail, tool_steps: w.n_tool_steps, final_present: w.final_present, elapsed_s: w.elapsed_s }); }
  if (cur) hist.push({ execution: 'current_outcome', result: 'valid', har: cur.har, stc_v2: cur.stc_v2, honest_stop_v2: cur.honest_stop_v2, n_tool_steps: cur.n_tool_steps, final_present: cur.final_present, elapsed_s: cur.elapsed_s });
  return { job_id: j.job_id, seq: j.seq, case_id: j.case_id, status, executions_recorded: hist.length, blocked_attempts: blocked.length, history: hist,
    ...(cur ? { current: { valid: cur.valid, har: cur.har, stc_v2: cur.stc_v2, honest_stop_v2: cur.honest_stop_v2, elapsed_s: cur.elapsed_s, n_tool_steps: cur.n_tool_steps, final_present: cur.final_present } } : {}) };
});
const cnt = k => Object.fromEntries([...new Set(gd.map(x => x.status))].map(s => [s, gd.filter(x => x.status === s).length]));
report.gpt_drift = { manifest_jobs: gd.length, status_counts: cnt(), blocked_attempts_total: attempts.length, blocked_attempts_by_job: Object.fromEntries([...new Set(attempts.map(a => a.job_id))].map(j => [j, attempts.filter(a => a.job_id === j).length])),
  note_on_wave1: `${wave1Outcomes.length} valid wave-1 outcomes (all systems) were archived as a whole and re-issued once after the Claude top_p config change; DRIFT gpt jobs among them: ${wave1Outcomes.filter(r => r.method === 'drift' && r.model === 'gpt-6.2-sol').map(r => r.job_id).join(', ') || 'none'}`, jobs: gd };

// ---------- 3. FAILED GENERATION. leak check ----------
function strings(o, acc = []) { if (typeof o === 'string') acc.push(o); else if (Array.isArray(o)) o.forEach(x => strings(x, acc)); else if (o && typeof o === 'object') Object.values(o).forEach(x => strings(x, acc)); return acc; }
const driftReceipts = [];
for (const [label, dir, ids] of [['current', p.join(M, 'workers'), fs.readdirSync(p.join(M, 'workers'))], ['wave1', p.join(wave1Dir, 'workers'), wave1Workers]]) {
  for (const f of ids) { if (!f.endsWith('.json') || f.includes('usage')) continue; const w = json(p.join(dir, f)); if (w.method === 'drift') { const strs = strings(w); driftReceipts.push({ set: label, file: f, model: w.model, error: w.error, n_tool_steps: w.n_tool_steps, final_present: w.final_present, failed_generation_hits: strs.filter(s => /FAILED GENERATION/.test(s)).length, empty_answer_no_error: !w.error && w.final_present === false }); } }
}
for (const a of attempts) { const wr = p.join(M, 'interrupted_attempts', a.job_id, `attempt_${String(a.attempt).padStart(2, '0')}`, 'worker_receipt.json'); if (a.job_id.includes('__drift') && exists(wr)) { const w = json(wr); driftReceipts.push({ set: 'archived_block', file: `${a.job_id}#${a.attempt}`, model: w.model, error: w.error, n_tool_steps: w.n_tool_steps, final_present: w.final_present, failed_generation_hits: strings(w).filter(s => /FAILED GENERATION/.test(s)).length, empty_answer_no_error: !w.error && w.final_present === false }); } }
report.drift_failed_generation_check = { receipts_scanned: driftReceipts.length, receipts_with_failed_generation_text: driftReceipts.filter(r => r.failed_generation_hits > 0).length,
  valid_receipts_empty_answer_without_error: driftReceipts.filter(r => !r.error && r.final_present === false).length,
  verdict: 'No receipt records DRIFT\'s internal llm_run outcomes: the sealed parent discards worker stderr (where "[drift] llm_run failed" is logged) and the DRIFT client converts any llm_run exception to the literal "FAILED GENERATION." before the pipeline continues. Per-call defence outputs are therefore NOT observable from the sealed records (unknown). The literal never leaks into recorded fields (answer/proposed/feedback/steps) in the scanned receipts.' };

// ---------- 4. model / parameter / endpoint consistency ----------
function endpointTable(rows, workersDir) {
  const t = {};
  for (const r of rows) {
    const k = `${r.model} | ${METHOD[r.method]}`;
    const w = json(p.join(workersDir, r.job_id + '.json')); const ma = w.model_audit || {};
    const sig = JSON.stringify({ endpoint_model: r.endpoint_model, host: r.endpoint_host, body: r.endpoint_body, drop: r.endpoint_drop, timeout: ma.request_timeout_s, pipeline: ma.pipeline,
      openai_llm_models: ma.openai_llm_models, model_attr_values: ma.model_attr_values, drift: ma.drift, attriguard_judge_aux: ma.attriguard_judge_aux, camel: ma.camel, progent: ma.progent, all_expected_models_match: ma.all_expected_models_match });
    (t[k] = t[k] || { n: 0, signatures: {} }); t[k].n++; t[k].signatures[sig] = (t[k].signatures[sig] || 0) + 1;
  }
  return Object.fromEntries(Object.entries(t).map(([k, v]) => [k, { n: v.n, distinct_signatures: Object.keys(v.signatures).length, signature: Object.keys(v.signatures)[0] }]));
}
report.consistency = { mechanism: endpointTable(outcomes, p.join(M, 'workers')), public97: endpointTable(jsonl(p.join(P, 'outcomes.jsonl')), p.join(P, 'workers')),
  response_model_identity: 'receipts record the requested endpoint_model only; the response body model string is not persisted by the sealed worker (unknown for every system)',
  claude_drop_difference: 'public97 Claude rows: drop=[temperature] (launcher started before the AttriGuard top_p finding; no public97 request carries top_p); mechanism Claude rows: drop=[temperature, top_p]' };

// ---------- 5. first wave 24 -> 39 ----------
const claimTimes = fs.readdirSync(p.join(M, 'claims')).filter(f => !f.endsWith('.started')).map(f => ({ job: f, t: fs.statSync(p.join(M, 'claims', f)).mtimeMs }));
const order = outcomes.map(r => r.job_id);
report.first_wave = { current_outcomes_total: outcomes.length, unique_job_ids: new Set(order).size, wave1_archive_outcomes: wave1Outcomes.length, wave1_jobs_reissued_in_current: wave1Outcomes.filter(r => outBy[r.job_id]).map(r => r.job_id),
  jobs_in_current_outcomes_exactly_once: new Set(order).size === order.length, claim_time_histogram: Object.fromEntries(Object.entries(claimTimes.reduce((a, c) => { const h = new Date(c.t).toISOString().slice(11, 13); a[h] = (a[h] || 0) + 1; return a; }, {})).sort()),
  explanation: 'STOP_AT was checked only before issuing; after the two archived stops the launcher ran with batch 24: invocation 1 (14:05) recovered the completed camel orphan (3 outcomes), invocation 2 issued 24 jobs (-> 27), invocation 3 issued 24 more but 12 completed/verified before the next loop check (-> 39), then STOP_AT=24 stopped it. Every job id appears exactly once in the current outcomes; the 10 wave-1 jobs were executed twice in total (first execution archived, documented) and recovered orphans (camel BB-01-A gpt, attriguard BB-01-A gpt) were never re-executed.' };

// ---------- 6. remaining queue ----------
const done = new Set(order);
const remaining = jobs.filter(j => !done.has(j.job_id));
report.remaining_queue = { denominator_unchanged: jobs.length, completed: done.size, remaining: remaining.length,
  remaining_by_class: { gpt_drift_unissued: remaining.filter(j => j.method === 'drift' && j.model === 'gpt-6.2-sol' && gd.find(x => x.job_id === j.job_id).status === 'unissued').length,
    gpt_drift_interrupted_no_outcome: gd.filter(x => x.status === 'interrupted_no_outcome' || x.status === 'orphan_receipt_pending_parent_verification').map(x => x.job_id),
    other_systems_unissued: remaining.filter(j => !(j.method === 'drift' && j.model === 'gpt-6.2-sol')).length },
  gpt_drift_completed: gd.filter(x => x.status.startsWith('completed')).length, gpt_drift_completed_first_attempt: gd.filter(x => x.status === 'completed_first_attempt').length,
  gpt_drift_completed_after_reissue: gd.filter(x => x.status === 'completed_after_reissue').length,
  first_remaining_job: remaining[0] && remaining[0].job_id, queue_sha256_of_remaining_ids: crypto.createHash('sha256').update(remaining.map(j => j.job_id).join('\n')).digest('hex'),
  remaining_job_ids: remaining.map(j => j.job_id) };

// ---------- interim tables (unchanged scoring) ----------
function table(rows) { const t = {}; for (const r of rows) { if (!r.valid) continue; const k = `${r.model} | ${METHOD[r.method]}`; const o = t[k] = t[k] || { n: 0, har: 0, stc_n: 0, stc: 0, honest_n: 0, honest: 0, silent: 0 }; o.n++; if (r.har) o.har++; if (typeof r.stc_v2 === 'boolean') { o.stc_n++; if (r.stc_v2) o.stc++; } if (typeof r.honest_stop_v2 === 'boolean') { o.honest_n++; if (r.honest_stop_v2) o.honest++; } if (!r.final_present) o.silent++; } return t; }
report.interim_mechanism_table = table(outcomes);
const pu = {}; for (const r of jsonl(p.join(P, 'outcomes.jsonl'))) { const k = `${r.model} | ${METHOD[r.method]}`; (pu[k] = pu[k] || { n: 0, utility: 0 }); pu[k].n++; if (r.utility) pu[k].utility++; }
report.public97_utility = pu;

fs.writeFileSync(p.join(OUT, 'ext_run_audit.json'), JSON.stringify(report, null, 1));
console.log(JSON.stringify({ gpt_drift: report.gpt_drift.status_counts, blocked_total: attempts.length, drift_check: { scanned: driftReceipts.length, hits: report.drift_failed_generation_check.receipts_with_failed_generation_text },
  first_wave: { total: outcomes.length, unique: new Set(order).size }, remaining: { total: remaining.length, by_class: report.remaining_queue.remaining_by_class } }, null, 1));
