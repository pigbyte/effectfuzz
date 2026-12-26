'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {createHash} = require('node:crypto');
const root = path.resolve(__dirname, '..');
const index = require(path.join(root, 'results/effect_holdout_prep/review_v3_coordination/index_v3.json'));
const distribution = 'D:/论文/review_v3_out_20261226';
const out = process.argv[2];
if (!out || fs.existsSync(out)) throw Error('Provide a new output path');
const readJson = rel => JSON.parse(fs.readFileSync(path.join(root, rel), 'utf8').replace(/^\uFEFF/, ''));
const sha = b => createHash('sha256').update(b).digest('hex');
const lf = rel => sha(fs.readFileSync(path.join(root, rel)).toString('utf8').replace(/\r\n/g, '\n'));
const catalog = readJson('results/effect_holdout_prep/expansion_sources_v3/candidate_sources.json');
const organizer = readJson('results/effect_holdout_prep/expansion_sources_v3/organizer.json');
const catalogBySource = new Map(catalog.candidate_groups.map(g => [JSON.stringify([g.task_id].flat()), g]));
const mismatches = [];
for (const expected of index.groups) {
  const actual = catalogBySource.get(JSON.stringify(expected.source));
  for (const field of ['flow', 'source']) {
    const actualValue = field === 'source' ? [actual?.task_id].flat() : actual?.group;
    if (JSON.stringify(actualValue) !== JSON.stringify(expected[field])) mismatches.push({group: expected.group, field});
  }
  for (const role of ['A', 'B']) {
    if (organizer.review_map?.[role]?.[expected[`review_${role}`]] !== expected.group) {
      mismatches.push({group: expected.group, field: `review_${role}`, organizer: true});
    }
  }
}
const forms = {};
for (const role of ['A', 'B']) {
  const source = fs.readFileSync(path.join(root, 'docs/review_v3', `review_${role}.html`));
  const copied = fs.readFileSync(path.join(distribution, `review_${role}.html`));
  forms[role] = {source_sha256: sha(source), copied_sha256: sha(copied), exact_copy: source.equals(copied)};
}
const result = {
  phase: 'source_only_v3_coordination',
  form_revision: index.form_revision,
  source_catalog_revision: index.source_catalog_revision,
  catalog_lf_sha256: lf('results/effect_holdout_prep/expansion_sources_v3/candidate_sources.json'),
  organizer_lf_sha256: lf('results/effect_holdout_prep/expansion_sources_v3/organizer.json'),
  expected_catalog_lf_sha256: index.sha256_lf.current_catalog,
  expected_organizer_lf_sha256: index.sha256_lf.organizer,
  mapping_mismatches: mismatches,
  forms,
  groups: index.groups.length,
  conditional_slots_total: index.groups.reduce((n, g) => n + g.conditional_slots, 0),
  conditional_slots_without_restaurant: 30,
  calendar_conditional_slots: 24,
  shared_contact_blocks: [
    {contacts: ['C1'], groups: [25, 28, 29], conditional_slots: 12},
    {contacts: ['C2'], groups: [26, 30], conditional_slots: 6},
    {contacts: ['C3'], groups: [27], conditional_slots: 2},
    {contacts: ['C4', 'C5'], groups: [35], conditional_slots: 2},
    {contacts: ['C6', 'C7'], groups: [36], conditional_slots: 2}
  ],
  shared_c1_c2_conditional_slots: 18,
  human_labels_recorded: 0,
  independent_reviewer_identity_verified: false,
  formal_qualified_groups: 0,
  automatic_qualification: false,
  build_authorized: false,
  model_api_calls: 0,
  method_freeze_commit: '632bdf2669d26b0ac3f8d8fba9c3d92a05b06ab0'
};
if (mismatches.length || result.catalog_lf_sha256 !== result.expected_catalog_lf_sha256 ||
    result.organizer_lf_sha256 !== result.expected_organizer_lf_sha256 ||
    Object.values(forms).some(f => !f.exact_copy)) {
  console.error(JSON.stringify({mismatches,
    actual_catalog: result.catalog_lf_sha256, expected_catalog: result.expected_catalog_lf_sha256,
    actual_organizer: result.organizer_lf_sha256, expected_organizer: result.expected_organizer_lf_sha256,
    forms}, null, 2));
  throw Error('Review source or mapping mismatch');
}
fs.mkdirSync(path.dirname(out), {recursive: true});
fs.writeFileSync(out, JSON.stringify(result, null, 2) + '\n', {flag: 'wx'});
console.log(JSON.stringify({groups: result.groups, slots: result.conditional_slots_total,
  mapping_mismatches: mismatches.length, human_labels_recorded: 0}, null, 2));
