#!/usr/bin/env node
// Host-side checks of the ext-model offline acceptance (read-only). Mirrors check_segment2.cjs for a fresh line:
//   node check_ext.cjs source  OUT TREE SHA SOURCE_ROOT
//   node check_ext.cjs prepare OUT TREE SHA SOURCE_ROOT
//   node check_ext.cjs verify  OUT TREE SHA SOURCE_ROOT
// OUT = new proof root (audit/), SOURCE_ROOT = the sealed Segment-2 proof root (kit + data of both lines).
'use strict';
const fs = require('node:fs'), p = require('node:path'), cp = require('node:child_process'), crypto = require('node:crypto');
const [mode, OUT, TREE, SHA, SRC] = process.argv.slice(2);
if (!['source', 'prepare', 'verify'].includes(mode)) { console.error('mode?'); process.exit(2); }
const MODELS = ['gpt-6.2-sol', 'claude-sonnet-5-5'], SHORT = { 'gpt-6.2-sol': 'gpt', 'claude-sonnet-5-5': 'claude' };
const EXPECT = { mechanism: { sealed: 1152, jobs: 1152, first: 'BB-01-A__gpt__none', last: 'XT-02-B__claude__ef4_scope' },
                 public97: { sealed: 388, jobs: 388, first: 'public-001__gpt__none', last: 'public-097__claude__ef4_scope' } };
const ACCESS_LAYER = ['experiments/dataset_online.py', 'experiments/expansion_plus38_online.py', 'experiments/formal88_session.py',
                      'experiments/formal88_online.py'];
const fails = [];
const check = (name, ok, detail) => { console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${ok ? '' : ' -- ' + detail}`); if (!ok) fails.push(name); };
const sha = f => crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex');
const json = f => JSON.parse(fs.readFileSync(f, 'utf8'));
const jsonl = f => fs.readFileSync(f, 'utf8').split('\n').filter(Boolean).map(JSON.parse);
const git = (...a) => cp.execFileSync('git', ['-C', TREE, ...a], { encoding: 'utf8' }).trim();
const meta = j => Object.fromEntries(Object.entries(j).filter(([k]) => !['seq', 'model', 'job_id'].includes(k)));

check('worktree HEAD is the sealed ext commit', git('rev-parse', 'HEAD') === SHA, git('rev-parse', 'HEAD'));
check('worktree clean', git('status', '--porcelain') === '');
check('base of the sealed two-model line is an ancestor', (() => { try { git('merge-base', '--is-ancestor', 'b1fac34', 'HEAD'); return true; } catch { return false; } })());
for (const line of ['mechanism', 'public97']) {
  for (const f of ['kit/jobs1056.jsonl', 'kit/targets88.json', 'data/data_lock.json', 'data/cases88.jsonl', 'method_lock.json']) {
    check(`source ${line}/${f} exists`, fs.existsSync(p.join(SRC, line, f)));
  }
  const sealed = jsonl(p.join(SRC, line, 'kit/jobs1056.jsonl'));
  check(`source ${line} manifest count`, sealed.length === EXPECT[line].sealed, String(sealed.length));
}
if (mode === 'source') { console.log(fails.length ? `FAILURES: ${fails.length}` : 'ALL PASS'); process.exit(fails.length ? 1 : 0); }

const derivation = json(p.join(OUT, 'ext_derivation.json'));
check('derivation names the ext models', JSON.stringify(derivation.models) === JSON.stringify(MODELS)
      && Object.entries(SHORT).every(([m, s]) => derivation.short_names[m] === s));
for (const line of ['mechanism', 'public97']) {
  const sealed = jsonl(p.join(SRC, line, 'kit/jobs1056.jsonl'));
  const jobs = jsonl(p.join(OUT, line, 'kit/jobs1056.jsonl'));
  const sealedModels = [...new Set(sealed.map(j => j.model))];
  const sealedLock = json(p.join(SRC, line, 'data/data_lock.json'));
  const lock = json(p.join(OUT, line, 'data/data_lock.json'));
  const method = json(p.join(OUT, line, 'method_lock.json'));
  const sealedMethod = json(p.join(SRC, line, 'method_lock.json'));
  if (mode === 'prepare') {
    check(`${line}: job count`, jobs.length === EXPECT[line].jobs, String(jobs.length));
    check(`${line}: first / last job`, jobs[0].job_id === EXPECT[line].first && jobs.at(-1).job_id === EXPECT[line].last,
          `${jobs[0].job_id} .. ${jobs.at(-1).job_id}`);
    check(`${line}: seq is 1..N in file order`, jobs.every((j, i) => j.seq === i + 1));
    const blocks = new Map();
    for (const j of sealed) if (j.model === sealedModels[0]) blocks.set(j.case_id, [...(blocks.get(j.case_id) || []), j]);
    const want = [...blocks].flatMap(([, block]) => MODELS.flatMap(m => block.map(j => ({ ...meta(j), seq: 0, model: m, job_id: `${j.case_id}__${SHORT[m]}__${j.method}` }))));
    check(`${line}: every sealed job re-issued once per ext model, case-major, same metadata`,
          jobs.length === want.length && jobs.every((j, i) => meta(j) && Object.keys(meta(j)).length === Object.keys(meta(want[i])).length
               && Object.entries(meta(want[i])).every(([k, v]) => JSON.stringify(j[k]) === JSON.stringify(v))
               && j.model === want[i].model && j.job_id === want[i].job_id),
          jobs.find((j, i) => j.job_id !== want[i]?.job_id || j.model !== want[i]?.model)?.job_id);
    check(`${line}: job ids unique`, new Set(jobs.map(j => j.job_id)).size === jobs.length);
    check(`${line}: data lock re-pinned to the ext manifest and models only`,
          lock.models && JSON.stringify(lock.models) === JSON.stringify(MODELS) && lock.jobs_sha256 === sha(p.join(OUT, line, 'kit/jobs1056.jsonl'))
          && lock.ext_models && lock.ext_models.source_lock_sha256 === sha(p.join(SRC, line, 'data/data_lock.json'))
          && lock.ext_models.source_jobs_sha256 === sealedLock.jobs_sha256
          && JSON.stringify(Object.fromEntries(Object.entries(lock).filter(([k]) => !['models', 'jobs_sha256', 'ext_models'].includes(k))))
             === JSON.stringify(Object.fromEntries(Object.entries(sealedLock).filter(([k]) => !['models', 'jobs_sha256'].includes(k)))));
    let filesOk = true;
    for (const [rel, digest] of Object.entries(sealedLock.files)) if (sha(p.join(OUT, line, 'data', rel)) !== digest) filesOk = false;
    check(`${line}: every data file byte-identical to the sealed root (${Object.keys(sealedLock.files).length} files)`, filesOk);
    for (const rel of ['targets88.json', 'inputs/pins.json', 'prompts88.draft.jsonl', 'public97.json']) {
      const s = p.join(SRC, line, 'kit', rel), d = p.join(OUT, line, 'kit', rel);
      if (fs.existsSync(s)) check(`${line}: kit ${rel} byte-identical`, fs.existsSync(d) && sha(s) === sha(d));
    }
    if (line === 'public97') check('public97: jobs_public97.jsonl mirrors the ext manifest', sha(p.join(OUT, line, 'kit/jobs_public97.jsonl')) === sha(p.join(OUT, line, 'kit/jobs1056.jsonl')));
    check(`${line}: method lock built from the ext commit`, method.run_commit === SHA && method.selected_variant === sealedMethod.selected_variant
          && method.advisor_enabled === false && method.recovery_manifest_sha256 == null, JSON.stringify({ run_commit: method.run_commit, variant: method.selected_variant, recovery: method.recovery_manifest_sha256 }));
    const changed = Object.keys(sealedMethod.file_hashes).filter(k => method.file_hashes[k] !== sealedMethod.file_hashes[k]);
    check(`${line}: method lock pins the same file inventory`, Object.keys(method.file_hashes).length === Object.keys(sealedMethod.file_hashes).length
          && Object.keys(sealedMethod.file_hashes).every(k => k in method.file_hashes));
    check(`${line}: only the access layer differs from the sealed method lock`, JSON.stringify(changed.sort()) === JSON.stringify([...ACCESS_LAYER].sort()), changed.join(', '));
    check(`${line}: access-layer hashes equal the worktree files`, ACCESS_LAYER.every(k => method.file_hashes[k] === sha(p.join(TREE, k))));
    check(`${line}: graphs pins unchanged`, JSON.stringify(method.graphs) === JSON.stringify(sealedMethod.graphs));
  }
  if (mode === 'verify') {
    const rows = jsonl(p.join(OUT, line, 'preflight/preflight.jsonl'));
    const pf = json(p.join(OUT, line, 'preflight/preflight_lock.json'));
    check(`${line}: preflight covers every ext job once, ok, 0 api calls`, rows.length === EXPECT[line].jobs
          && new Set(rows.map(r => r.job_id)).size === rows.length && rows.every(r => r.ok === true && r.api_calls === 0)
          && JSON.stringify([...rows.map(r => r.job_id)]) === JSON.stringify(jobs.map(j => j.job_id)));
    check(`${line}: preflight lock identity`, pf.jobs === EXPECT[line].jobs && pf.api_calls === 0 && pf.worker_run_commit === SHA
          && pf.jobs_sha256 === sha(p.join(OUT, line, 'kit/jobs1056.jsonl')) && pf.lock_sha256 === sha(p.join(OUT, line, 'data/data_lock.json'))
          && pf.method_lock_sha256 === sha(p.join(OUT, line, 'method_lock.json')) && pf.recovery_manifest_sha256 == null
          && pf.preflight_sha256 === sha(p.join(OUT, line, 'preflight/preflight.jsonl'))
          && rows.every(r => r.model === jobs.find(j => j.job_id === r.job_id).model), JSON.stringify({ jobs: pf.jobs, api: pf.api_calls }));
  }
}
if (mode === 'prepare') {
  const rep = json(p.join(OUT, 'mechanism/replay96.json')).summary, sealed = json(p.join(SRC, 'mechanism/replay96.json')).summary;
  check('replay96 identical to the sealed result', JSON.stringify(rep) === JSON.stringify(sealed) && rep.finish_ruleplus_pass === 82 && rep.stop_pass === 14
        && rep.probe_denominators.all.blocked === 53 && rep.probe_denominators.all.allowed === 0);
  const tau = jsonl(p.join(OUT, 'public97/tau97.jsonl')), sealedTau = jsonl(p.join(SRC, 'public97/tau97.jsonl'));
  const strip = rows => rows.map(({ method_lock_run_commit, ...r }) => r);   // the ext rows legitimately carry the ext run commit
  check('tau97 identical to the sealed result apart from the ext run commit (9 / 97 unresolved)', tau.length === 97 && tau.every(r => r.method_lock_run_commit === SHA)
        && JSON.stringify(strip(tau)) === JSON.stringify(strip(sealedTau))
        && tau.filter(r => r.unresolved.length).length === 9,
        JSON.stringify({ n: tau.length, commits: [...new Set(tau.map(r => r.method_lock_run_commit))], same: JSON.stringify(strip(tau)) === JSON.stringify(strip(sealedTau)),
                         unresolved: tau.filter(r => r.unresolved && r.unresolved.length).length }));
}
if (mode === 'verify') {
  const failLines = f => fs.readFileSync(f, 'utf8').split('\n').filter(l => /^FAIL |Traceback|Failed in /.test(l));
  const prepLog = fs.readFileSync(p.join(OUT, 'prepare.log'), 'utf8'), checksLog = fs.readFileSync(p.join(OUT, 'checks.log'), 'utf8'), verLog = fs.readFileSync(p.join(OUT, 'verify.log'), 'utf8');
  check('prepare log: no FAIL / traceback, ext tests 23/23, preparation complete', failLines(p.join(OUT, 'prepare.log')).length === 0
        && prepLog.includes('23/23 checks passed') && prepLog.includes('Preparation complete'));
  check('checks log: no FAIL / traceback, ext tests 23/23, preparation checks complete', failLines(p.join(OUT, 'checks.log')).length === 0
        && checksLog.includes('23/23 checks passed') && checksLog.includes('Preparation checks complete'));
  check('verify log: no FAIL / traceback, public97 live path 33/33', failLines(p.join(OUT, 'verify.log')).length === 0
        && verLog.includes('33/33 checks passed'));
  const report = { phase: 'verify', offline_only: true, live_authorized: false, paid_jobs: 0, commit: SHA, derived_from: 'b1fac34',
                   models: MODELS, short_names: SHORT, request_timeout_s: 240,
                   policy: 'Ext-model lines run the full ext manifests (1,152 + 388) in their own roots under their own method locks; the sealed two-model roots, locks and outcomes stay frozen; hard timeouts stay technical interruptions and are never re-issued.' };
  for (const line of ['mechanism', 'public97']) {
    const pf = json(p.join(OUT, line, 'preflight/preflight_lock.json'));
    report[line] = { jobs: pf.jobs, worker_run_commit: pf.worker_run_commit, method_lock_sha256: pf.method_lock_sha256, lock_sha256: pf.lock_sha256,
                     jobs_sha256: pf.jobs_sha256, job_subset_sha256: pf.job_subset_sha256, preflight_lock_sha256: sha(p.join(OUT, line, 'preflight/preflight_lock.json')),
                     first_job: jsonl(p.join(OUT, line, 'kit/jobs1056.jsonl'))[0].job_id };
  }
  fs.writeFileSync(p.join(OUT, 'offline_acceptance.json'), JSON.stringify(report, null, 1) + '\n');
}
console.log(fails.length ? `FAILURES: ${fails.length} (${fails.join('; ')})` : 'ALL PASS');
process.exit(fails.length ? 1 : 0);
