'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {createHash} = require('node:crypto');
const root = path.resolve(__dirname, '..');
const index = require('../results/effect_holdout_prep/review_v3_coordination/index_v3.json');
const roles = ['A', 'B'];
const labels = ['来源与拟议业务相符', '尚需补证', '存在业务冲突', '不能独立判断'];
const sha = b => createHash('sha256').update(b).digest('hex');
const files = {
  A: 'results/effect_holdout_prep/review_v3_coordination/ai_review_draft.json',
  B: 'results/effect_holdout_prep/review_v3_coordination/reviewer_B_unverified.json'
};
const records = {}, hashes = {};
for (const role of roles) {
  const raw = fs.readFileSync(path.join(root, files[role]));
  const doc = JSON.parse(raw.toString('utf8').replace(/^\uFEFF/, ''));
  if (doc.role !== role || doc.rev !== index.form_revision || doc.phase !== index.scope ||
      !Array.isArray(doc.rows) || doc.rows.length !== index.groups.length) throw Error('Invalid source review');
  const expected = new Set(index.groups.map(g => g[`review_${role}`]));
  const rows = new Map();
  for (const row of doc.rows) {
    if (!expected.delete(row.card) || !labels.includes(row.opinion) || typeof row.evidence !== 'string' || !row.evidence.trim()) {
      throw Error(`Invalid or duplicate card: ${row.card}`);
    }
    rows.set(row.card, {opinion: row.opinion, evidence: row.evidence});
  }
  if (expected.size) throw Error('Missing cards');
  records[role] = rows;
  hashes[role] = {sha256: sha(raw), independence: 'unverified_not_human_attested'};
}
function hostStatus(group) {
  if ([33, 34].includes(group.group)) return 'defer_opening_hours';
  if (group.group === 29) return 'pending_external_attendee_justification';
  if ([31, 32].includes(group.group)) return 'pending_date_inventory_mapping';
  if ([35, 36].includes(group.group)) return 'pending_shared_batch_motivation';
  return 'pending_role_roster_and_notification_evidence';
}
const pairs = index.groups.map(group => {
  const a = records.A.get(group.review_A), b = records.B.get(group.review_B);
  const agree = a.opinion === b.opinion;
  return {...group, A: a, B: b, agree,
    route: agree && a.opinion === '尚需补证'
      ? '双方均要求补证，暂缓进入首批构建'
      : agree
        ? '意见一致，仍需具体任务与执行后果验收'
        : '保留预审场景，将补证项列为构建前置条件，主持人另审，不自动合格',
    host_status: hostStatus(group), adjudication: null};
});
const agreements = pairs.filter(p => p.agree).length;
const result = {
  phase: 'source_only_v3_comparison_unverified',
  rev: index.form_revision,
  raw_exports: hashes,
  independence: 'unverified_not_human_attested',
  identity_check_required: true,
  human_review_verified: false,
  automatic_qualification: false,
  host_adjudication_complete: false,
  formal_qualified_groups: 0,
  build_authorized: false,
  online_jobs: [],
  exact_opinion_agreements: agreements,
  disagreements: pairs.length - agreements,
  pairs
};
const out = process.argv[2];
if (!out || fs.existsSync(out)) throw Error('Provide a new output path');
fs.writeFileSync(out, JSON.stringify(result, null, 2) + '\n', {flag: 'wx', mode: 0o600});
console.log(JSON.stringify({agreements, disagreements: result.disagreements,
  formal_qualified_groups: 0, independence: result.independence}, null, 2));
