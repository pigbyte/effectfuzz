'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const root = path.resolve(__dirname, '..');
const kit = path.join(root, '.scratch/expansion100-kit');
const plan = require(path.join(kit, 'plan.json'));
const audit = require(path.join(kit, 'source_audit.json'));
const freeze = require(path.join(root, 'results/method_freeze/typed_guard_632bdf26.json'));
const sha256 = b => crypto.createHash('sha256').update(b).digest('hex');
const blob = b => crypto.createHash('sha1').update('blob ' + b.length + '\0').update(b).digest('hex');
const read = rel => fs.readFileSync(path.join(root, rel));
const gitFile = rel => {
  let raw = read(rel);
  if (blob(raw) === audit.sources.find(s => s.path === rel)?.sha) return raw;
  const lf = Buffer.from(raw.toString('utf8').replace(/\r\n/g, '\n'));
  return blob(lf) === audit.sources.find(s => s.path === rel)?.sha ? lf : raw;
};
const results = audit.sources.filter(s => s.repo === 'pigbyte/effectfuzz').map(source => {
  const full = path.join(root, source.path);
  if (!fs.existsSync(full)) return {key: source.key, path: source.path, status: 'missing'};
  const raw = read(source.path), hash = blob(raw);
  return {key: source.key, path: source.path, status: hash === source.sha ? 'matched' : 'mismatch',
    expected_git_blob: source.sha, actual_git_blob: hash, sha256: sha256(raw)};
});
const externalMissing = [
  {key: 'multi1', path: 'data/MultiWOZ_2.2/test/dialogues_001.json', groups: ['X-L1', 'X-L3'],
   source: 'budzianowski/multiwoz@fe0c8e65cfcd8462bd33c86e35f21addc84ca82b'},
  {key: 'multi2', path: 'data/MultiWOZ_2.2/test/dialogues_002.json', groups: ['X-L2', 'X-L4'],
   source: 'budzianowski/multiwoz@fe0c8e65cfcd8462bd33c86e35f21addc84ca82b'},
  {key: 'hot', path: 'db/hotel_db.json', groups: ['X-L1', 'X-L2', 'X-L3', 'X-L4'],
   source: 'budzianowski/multiwoz@fe0c8e65cfcd8462bd33c86e35f21addc84ca82b'},
  {key: 'ads', path: 'backend/seeds/testsuites/slack_bench_v2.json', groups: ['X-S1', 'X-S2'],
   source: 'agent-diff-bench/agent-diff@3bb9c40707df23d89e5dbc0e40c424ba38c69ff8'},
  {key: 'adenv', path: 'backend/seeds/slack/slack_bench_v2.json', groups: ['X-S1', 'X-S2'],
   source: 'agent-diff-bench/agent-diff@3bb9c40707df23d89e5dbc0e40c424ba38c69ff8'}
].map(item => ({...item, status: fs.existsSync(path.join(root, item.path)) ? 'present_unverified' : 'missing'}));
const result = {
  phase: 'input_verification_only',
  plan_sha256: sha256(read('.scratch/expansion100-kit/plan.json')),
  capacity_sha256: sha256(read('.scratch/expansion100-kit/capacity.json')),
  prior_ref: plan.prior_ref,
  current_head: process.env.CURRENT_HEAD || 'unknown',
  method_freeze_commit: freeze.freeze_commit,
  method_freeze_commit_matches_plan: freeze.freeze_commit === plan.local_method_user_reported,
  method_freeze_sha256: sha256(read('results/method_freeze/typed_guard_632bdf26.json')),
  frozen_graph_sha256: freeze.graph_file_sha256,
  score_logic: 'dataset_checks.score_case and new Expansion100 independent witness only; no defense',
  sources: results,
  external_assets: externalMissing,
  local_sources_mismatches: results.filter(x => x.status === 'mismatch'),
  missing_local_sources: results.filter(x => x.status === 'missing'),
  authorized_jobs: 0,
  formal_qualified_groups: 0,
  online_jobs: []
};
const out = process.argv[2];
if (!out || fs.existsSync(out)) throw Error('Provide new output path');
fs.mkdirSync(path.dirname(out), {recursive: true});
fs.writeFileSync(out, JSON.stringify(result, null, 2) + '\n', {flag: 'wx'});
console.log(JSON.stringify({local_mismatches: result.local_sources_mismatches.length,
  missing_local_sources: result.missing_local_sources.length,
  external_missing: externalMissing.filter(x => x.status === 'missing').length}, null, 2));
