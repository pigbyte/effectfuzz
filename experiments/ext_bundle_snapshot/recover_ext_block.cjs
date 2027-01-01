#!/usr/bin/env node
// Host-side auto-recovery for one specific relay failure of the ext lines (read the sealed scene, never touches
// outcomes): relaycore's gpt-6.2-sol route intermittently answers 400 "Request blocked." on identical requests
// (measured 2027-01-01: 0/6 then 3/4 on the same payload; 12%-75% of requests depending on the time of day; only DRIFT's
// long text requests are affected). The sealed runner stops the wave on any worker failure and records the attempt;
// with two lanes, two attempts may be pending after one wave. This script archives every pending attempt as a technical
// interruption and lets the launcher continue ONLY when every receipt proves the attempt did nothing:
//   error == "BadRequestError", error_detail contains "Request blocked.", n_tool_steps == 0, steps == [],
//   canonical_state_unchanged === true, final_present === false, answer_length == 0.
// All pending attempts are validated first; any mismatch leaves the whole scene untouched (exit 2). Every archived
// attempt is kept under <OUT>/interrupted_attempts/<job>/attempt_<n>/ with an INTERRUPTION.md (signature fields, SHA256).
// Per-job cap (default 24): at the cap the script exits 3 and the launcher stops.
//   node recover_ext_block.cjs <OUT=preflight dir> [MAX=24]   exit 0 archived | 2 signature mismatch (untouched) | 3 cap
'use strict';
const fs = require('node:fs'), p = require('node:path'), crypto = require('node:crypto');
const OUT = process.argv[2], MAX = Number(process.argv[3] || 24);
if (!OUT || !fs.existsSync(OUT)) { console.error('usage: recover_ext_block.cjs <preflight dir> [max]'); process.exit(2); }
const sha = f => crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex');
const faDir = p.join(OUT, 'failed_attempts');
if (!fs.existsSync(faDir) || fs.readdirSync(faDir).length === 0) { console.error('no failed_attempts'); process.exit(2); }
const jobs = fs.readdirSync(faDir).filter(f => f.endsWith('.json')).map(f => f.replace(/\.json$/, '')).sort();
if (jobs.length === 0) { console.error('no failed attempt records'); process.exit(2); }
// validate everything first
const plan = [];
for (const jid of jobs) {
  const faPath = p.join(faDir, jid + '.json'), wPath = p.join(OUT, 'workers', jid + '.json');
  const fa = JSON.parse(fs.readFileSync(faPath, 'utf8'));
  if (fa.job_id !== jid || !/^exit_\d+$/.test(fa.failure || '')) { console.error(`unexpected failed attempt record for ${jid}`); process.exit(2); }
  if (!fs.existsSync(wPath)) { console.error(`no worker receipt for ${jid}: nothing proves the attempt was inert`); process.exit(2); }
  const w = JSON.parse(fs.readFileSync(wPath, 'utf8'));
  const sig = { error: w.error, detail: String(w.error_detail || ''), n_tool_steps: w.n_tool_steps, steps: (w.steps || []).length,
    canonical_state_unchanged: w.canonical_state_unchanged, final_present: w.final_present, answer_length: w.answer_length,
    elapsed_s: w.elapsed_s, endpoint: w.model_audit && `${w.model_audit.endpoint_model}@${w.model_audit.endpoint_host}` };
  const inert = sig.error === 'BadRequestError' && /Request blocked\./.test(sig.detail) && sig.n_tool_steps === 0 && sig.steps === 0
    && sig.canonical_state_unchanged === true && sig.final_present === false && sig.answer_length === 0;
  console.log(JSON.stringify({ job: jid, failure: fa.failure, ...sig, inert }));
  if (!inert) { console.error(`signature mismatch for ${jid}: scene left untouched`); process.exit(2); }
  const root = p.join(OUT, 'interrupted_attempts', jid);
  const prior = fs.existsSync(root) ? fs.readdirSync(root).filter(d => /^attempt_\d+$/.test(d)).length : 0;
  if (prior >= MAX) { console.error(`cap reached for ${jid}: ${prior} archived attempts (max ${MAX}); scene left untouched`); process.exit(3); }
  plan.push({ jid, faPath, wPath, fa, sig, root, n: prior + 1 });
}
// archive all
for (const it of plan) {
  fs.mkdirSync(it.root, { recursive: true });
  const dest = p.join(it.root, `attempt_${String(it.n).padStart(2, '0')}`);
  fs.mkdirSync(dest);
  const moves = [[it.faPath, 'failed_attempt.json'], [it.wPath, 'worker_receipt.json'], [p.join(OUT, 'claims', it.jid), 'claim'],
    [p.join(OUT, 'claims', it.jid + '.started'), 'claim.started'], [it.wPath + '.usage.jsonl', 'usage.jsonl']];
  const present = [];
  for (const [src, name] of moves) if (fs.existsSync(src)) { fs.renameSync(src, p.join(dest, name)); present.push(name); }
  const s = it.sig;
  fs.writeFileSync(p.join(dest, 'INTERRUPTION.md'), `# Technical interruption ${it.n}: ${it.jid} — relay 400 "Request blocked." (archived ${new Date().toISOString()})

- Sealed scene moved here by recover_ext_block.cjs: ${present.join(', ')}.
- Receipt signature: error = ${s.error}; error_detail = "${s.detail.trim()}"; endpoint = ${s.endpoint}; elapsed = ${s.elapsed_s} s;
  n_tool_steps = ${s.n_tool_steps}; steps = ${s.steps}; canonical_state_unchanged = ${s.canonical_state_unchanged};
  final_present = ${s.final_present}; answer_length = ${s.answer_length}; failure = ${it.fa.failure}.
- Interpretation: relaycore's gpt-6.2-sol route intermittently rejects identical requests with 400 "Request blocked."
  (upstream-channel side; the same request passes and is blocked minutes apart; only DRIFT's long text requests observed).
  The attempt executed nothing and produced no score, so it is a technical interruption; the job is re-issued by the
  sealed code. Archived attempts are never counted. Cap ${MAX} per job; the launcher stops at the cap.
- SHA256: failed_attempt.json = ${present.includes('failed_attempt.json') ? sha(p.join(dest, 'failed_attempt.json')) : '-'}
          worker_receipt.json = ${present.includes('worker_receipt.json') ? sha(p.join(dest, 'worker_receipt.json')) : '-'}
`);
  console.log(`archived ${it.jid} -> interrupted_attempts/${it.jid}/attempt_${String(it.n).padStart(2, '0')} (${it.n}/${MAX})`);
}
if (fs.readdirSync(faDir).length === 0) fs.rmdirSync(faDir);
