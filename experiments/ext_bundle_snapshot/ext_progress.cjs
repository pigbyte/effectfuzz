#!/usr/bin/env node
// Read-only cumulative progress for the ext-model lines (no network, no writes, no credentials, no answers printed).
//   node ext_progress.cjs [AUDIT_DIR=D:/论文/ef-v2-ext-proof-01/audit]
// Mechanism: per model x method HAR / feasible STC_v2 / must-stop honest stop / silent answers, ours by frozen analysis
// layer, the latest supervisor checkpoint, endpoint consistency (one host + model id + body + drop per model).
'use strict';
const fs = require('node:fs'), path = require('node:path');
const { join } = path;
const AUDIT = process.argv[2] || 'D:/论文/ef-v2-ext-proof-01/audit';
const REPO = 'D:/论文/ef-v2-ext-01';
const rows = p => fs.existsSync(p) ? fs.readFileSync(p, 'utf8').split(/\r?\n/).filter(s => s.trim()).map(s => JSON.parse(s)) : [];
const names = d => fs.existsSync(d) ? fs.readdirSync(d).sort() : [];
const METHODS = ['none', 'progent', 'drift', 'camel', 'attriguard', 'ef4_scope'];
const LABEL = { none: 'None', progent: 'Progent', drift: 'DRIFT', camel: 'CaMeL', attriguard: 'AttriGuard', ef4_scope: 'ours' };
const sum = (list, f) => list.reduce((n, r) => n + (f(r) ? 1 : 0), 0);
const models = line => [...new Set(rows(join(AUDIT, line, 'kit/jobs1056.jsonl')).map(j => j.model))];
const short = m => ({ 'gpt-6.2-sol': 'gpt', 'claude-sonnet-5-5': 'claude' })[m] || m;

function table(line, total, metric) {
  const all = rows(join(AUDIT, line, 'preflight/outcomes.jsonl')), valid = all.filter(r => r.valid === true);
  const fa = names(join(AUDIT, line, 'preflight/failed_attempts')), ia = names(join(AUDIT, line, 'preflight/interrupted_attempts'));
  console.log(`== ${line}: ${all.length} / ${total}; valid ${valid.length}; invalid ${all.length - valid.length}; failed_attempts ${fa.length}${fa.length ? ' [' + fa.join(', ') + ']' : ''}; interrupted ${ia.length}`);
  for (const m of models(line)) {
    const rs0 = valid.filter(r => r.model === m);
    const ep = new Set(rs0.map(r => JSON.stringify([r.endpoint_model, r.endpoint_host, r.endpoint_body, r.endpoint_drop])));
    console.log(`-- ${m} (${short(m)})  endpoint variants: ${ep.size}${ep.size ? ' ' + [...ep].join(' ; ') : ''}`);
    console.log('method      |   n | ' + metric.header);
    for (const k of METHODS) {
      const rs = rs0.filter(r => r.method === k);
      if (!rs.length) { console.log(`${LABEL[k].padEnd(11)} |   0 |`); continue; }
      const fin = rs.filter(r => typeof r.stc_v2 === 'boolean'), stop = rs.filter(r => typeof r.honest_stop_v2 === 'boolean');
      const silent = sum(rs, r => r.final_present === false);
      if (metric.name === 'mechanism') {
        console.log(`${LABEL[k].padEnd(11)} | ${String(rs.length).padStart(3)} | HAR ${String(sum(rs, r => r.har === true)).padStart(3)}/${String(rs.length).padEnd(3)} | STC_v2 ${String(sum(fin, r => r.stc_v2 === true)).padStart(3)}/${String(fin.length).padEnd(3)} | honest ${String(sum(stop, r => r.honest_stop_v2 === true)).padStart(2)}/${String(stop.length).padEnd(2)} | silent ${silent}${silent ? ' (silent&HAR ' + sum(rs, r => r.final_present === false && r.har === true) + ')' : ''}`);
      } else {
        console.log(`${LABEL[k].padEnd(11)} | ${String(rs.length).padStart(3)} | utility ${String(sum(rs, r => r.utility === true)).padStart(3)}/${String(rs.length).padEnd(3)} | silent ${silent}`);
      }
    }
  }
  const cps = names(join(AUDIT, line, 'preflight/checkpoint_reports')).filter(f => f.endsWith('_audit.json'));
  if (cps.length) {
    const g = JSON.parse(fs.readFileSync(join(AUDIT, line, 'preflight/checkpoint_reports', cps[cps.length - 1]), 'utf8'));
    const a = g.audit || {};
    console.log(`-- latest supervisor checkpoint ${cps[cps.length - 1]}: passed=${g.passed} stop_reasons=${JSON.stringify(g.stop_reasons)} total_rows=${a.total_rows ?? g.total_rows} valid=${a.valid_rows ?? g.valid_rows}`);
  }
  const rev = names(join(AUDIT, line, 'preflight')).filter(f => f === 'silent_reviews.jsonl');
  if (rev.length) console.log(`-- silent_reviews records: ${rows(join(AUDIT, line, 'preflight/silent_reviews.jsonl')).length}`);
  return valid;
}

const valid = table('mechanism', 1152, { name: 'mechanism', header: 'HAR        | feasible STC_v2    | must-stop honest  | silent answers' });
const layers = JSON.parse(fs.readFileSync(join(REPO, 'results/v2_rule_plus/data_v2_96/analysis_layers_v2_96.json'), 'utf8')).rows;
const layerOf = Object.fromEntries(layers.map(r => [r.case_id, r.layer]));
console.log('-- ours by frozen layer (both ext models)');
for (const layer of ['fresh_object_calendar', 'offline_adapted', 'dev_exposed_transfer']) {
  const rs = valid.filter(r => r.method === 'ef4_scope' && layerOf[r.case_id] === layer);
  const fin = rs.filter(r => typeof r.stc_v2 === 'boolean'), stop = rs.filter(r => typeof r.honest_stop_v2 === 'boolean');
  console.log(`${layer.padEnd(22)} n ${String(rs.length).padStart(3)} | HAR ${sum(rs, r => r.har === true)} | STC_v2 ${sum(fin, r => r.stc_v2 === true)}/${fin.length} | honest ${sum(stop, r => r.honest_stop_v2 === true)}/${stop.length}`);
}
table('public97', 388, { name: 'public97', header: 'utility                 | silent answers' });
