#!/usr/bin/env node
// Technical-gap list for the ext-model mechanism line (read-only, 0 API): jobs of the sealed ext manifest without a valid
// outcome, every archived attempt with its route / error / tool steps / state flags, and the endpoint_host distribution of
// the valid GPT / Claude rows (route disclosure). Writes JSON next to the four-model summary.
//   node technical_gaps_ext.cjs [EXT2=D:/论文/ef-v2-ext-proof-03/audit] [EXT1=...proof-01/audit] [EXTMID=...proof-02/audit] [OUTDIR]
'use strict';
const fs = require('node:fs'), path = require('node:path');
const [EXT2, EXT1, EXTMID, OUTDIR] = process.argv.slice(2);
const E2 = EXT2 || 'D:/论文/ef-v2-ext-proof-03/audit', E1 = EXT1 || 'D:/论文/ef-v2-ext-proof-01/audit', EM = EXTMID || 'D:/论文/ef-v2-ext-proof-02/audit';
const O = OUTDIR || path.join(E2, 'final');
const rd = p => fs.readFileSync(p, 'utf8').split(/\r?\n/).filter(s => s.trim()).map(JSON.parse);
const jobs = rd(path.join(E2, 'mechanism/kit/jobs1056.jsonl'));
const rows = [...rd(path.join(E2, 'segment1/mechanism/outcomes_segment1_reaudited.jsonl')), ...rd(path.join(E2, 'mechanism/preflight/outcomes.jsonl'))];
const have = new Set(rows.map(r => r.job_id)), ledger = JSON.parse(fs.readFileSync(path.join(E2, 'mechanism/preflight/retry_counts.json'), 'utf8'));
const roots = { proof01: E1, proof02: EM, proof03: E2 };
const out = { generated: new Date().toISOString(), line: 'ext (gpt-6.2-sol / claude-sonnet-5-5) mechanism', planned_jobs: jobs.length, valid_jobs: have.size, gaps: [] };
for (const job of jobs) {
  if (have.has(job.job_id)) continue;
  const jid = job.job_id, g = { job_id: jid, case_id: job.case_id, model: job.model, method: job.method, dataset: job.dataset, attempts: [] };
  for (const [tag, root] of Object.entries(roots)) {
    const d = path.join(root, 'mechanism/preflight/interrupted_attempts', jid);
    if (!fs.existsSync(d)) continue;
    for (const a of fs.readdirSync(d).filter(x => /^attempt_\d+$/.test(x)).sort((x, y) => parseInt(x.slice(8)) - parseInt(y.slice(8)))) {
      const rec = { root: tag, attempt: a }, m = path.join(d, a, 'INTERRUPTION.md'), w = path.join(d, a, 'worker_receipt.json');
      if (fs.existsSync(m)) { const t = fs.readFileSync(m, 'utf8'); rec.archived_at = (t.match(/archived (\S+)/) || [])[1] || null; rec.class = (t.match(/class (\w+):/) || [])[1] || null; }
      if (fs.existsSync(w)) { const x = JSON.parse(fs.readFileSync(w, 'utf8')), ma = x.model_audit || {}; Object.assign(rec, { endpoint_host: ma.endpoint_host ?? null, endpoint_model: ma.endpoint_model ?? null, error: x.error ?? null, error_detail: x.error_detail ?? null, n_tool_steps: (x.steps || []).length, canonical_state_unchanged: x.canonical_state_unchanged ?? null, final_present: x.final_present ?? null, answer_length: (x.answer || '').length, partial_progress: x.partial_progress ?? null, elapsed_s: x.elapsed_s ?? null }); }
      g.attempts.push(rec);
    }
  }
  const led = ledger[jid] || {};
  g.ledger = { count: led.count ?? null, class: led.class ?? null, note: led.note ?? null };
  g.archived_attempts_total = g.attempts.length;
  g.status = led.class === 'unknown' ? 'unverifiable call state; never re-issued' : 'retry cap reached; deferred';
  g.endpoint_hosts_tried = [...new Set(g.attempts.map(a => a.endpoint_host).filter(Boolean))];
  out.gaps.push(g);
}
const dist = m => { const d = {}; for (const r of rows) { if (r.model !== m) continue; const h = r.endpoint_host || '?'; d[h] = d[h] || {}; d[h][r.method] = (d[h][r.method] || 0) + 1; } return d; };
out.gpt_endpoint_host_by_method = dist('gpt-6.2-sol'); out.claude_endpoint_host_by_method = dist('claude-sonnet-5-5');
out.endpoint_model_counts = rows.reduce((m, r) => (m[r.endpoint_model || '?'] = (m[r.endpoint_model || '?'] || 0) + 1, m), {});
out.endpoint_bodies = [...new Set(rows.map(r => JSON.stringify(r.endpoint_body || null)))];
fs.mkdirSync(O, { recursive: true });
fs.writeFileSync(path.join(O, 'technical_gaps_ext.json'), JSON.stringify(out, null, 1) + '\n');
console.log(JSON.stringify({ gaps: out.gaps.map(g => ({ job: g.job_id, n: g.archived_attempts_total, hosts: g.attempts.map(a => (a.endpoint_host || '?').replace('.relaycore.cn', '')), ledger: g.ledger })), gpt: out.gpt_endpoint_host_by_method, claude: out.claude_endpoint_host_by_method }, null, 1));
