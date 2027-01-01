#!/bin/bash
# Ext-model connectivity smoke: two paid jobs per model per line through the sealed live path (mechanism: cell BB-01-A x
# {none, ours}; public97: the first four ext jobs = public-001 x {none, ours} x both models), each in its own output
# directory after a no-key preflight of exactly that subset. The ext kit / data / method locks are mounted read-only.
#   GPT_KEY=... CLAUDE_KEY=... bash smoke_ext.sh          (8 paid sessions; delete D:/论文/ef-v2-ext-smoke-01 afterwards)
set -uo pipefail
export MSYS_NO_PATHCONV=1
SHA=badcf985d40fe8da026df4532563afeef6eb5300
TREE=D:/论文/ef-v2-ext-01
PROOF=D:/论文/ef-v2-ext-proof-01/audit
SMOKE=D:/论文/ef-v2-ext-smoke-01
[ "$(git -C "$TREE" rev-parse HEAD)" = "$SHA" ] || { echo "HEAD is not the sealed ext commit"; exit 1; }
[ -z "$(git -C "$TREE" status --porcelain)" ] || { echo "tree dirty"; exit 1; }
[ -s "$PROOF/offline_acceptance.json" ] || { echo "offline acceptance missing"; exit 1; }
[ -e "$SMOKE" ] && { echo "smoke dir exists: $SMOKE"; exit 1; }
: "${GPT_KEY:?set GPT_KEY}" "${CLAUDE_KEY:?set CLAUDE_KEY}"
mkdir -p "$SMOKE/mechanism" "$SMOKE/public97"
CREDS=$(GPT_KEY="$GPT_KEY" CLAUDE_KEY="$CLAUDE_KEY" node -e 'console.log(JSON.stringify({
  "gpt-6.2-sol": {key: process.env.GPT_KEY, url: "https://api.relaycore.cn/v1", model: "gpt-6.2-sol", body: {reasoning_effort: "low"}},
  "claude-sonnet-5-5": {key: process.env.CLAUDE_KEY, url: "https://api.relaycore.cn/v1", model: "claude-sonnet-5-5",
                        body: {reasoning_effort: "none"}, drop: ["temperature", "top_p"]}}))')
common=(-v "$TREE:/wfx:ro" -v "$PROOF:/audit:ro" -v "$SMOKE:/smoke:rw" -w /wfx
        -e PYTHONHASHSEED=0 -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUTF8=1 -e FORMAL88_RUN_COMMIT="$SHA"
        -e FORMAL88_MODELS=gpt-6.2-sol,claude-sonnet-5-5)
mech=(-e FORMAL88_KIT=/audit/mechanism/kit -e FORMAL88_DATA_DIR=/audit/mechanism/data -e FORMAL88_METHOD_LOCK=/audit/mechanism/method_lock.json
      -e FORMAL88_V2_CASES=BB-01-A -e FORMAL88_V2_METHODS=none,ef4_scope)
pub=(-e FORMAL88_KIT=/audit/public97/kit -e FORMAL88_DATA_DIR=/audit/public97/data -e FORMAL88_METHOD_LOCK=/audit/public97/method_lock.json
     -e PUBLIC97_SMOKE=4)
echo "== preflight (no key)  $(date +%H:%M:%S)"
docker run --rm --network none "${common[@]}" "${mech[@]}" docker-effectfuzz-net:autodojo python3 -B experiments/formal88_v2.py --preflight-all --run-commit "$SHA" --out-dir /smoke/mechanism 2>&1 | grep -v "^\[autodojo" | tail -3
docker run --rm --network none "${common[@]}" "${pub[@]}" docker-effectfuzz-net:autodojo python3 -B experiments/formal88_public97.py --preflight-all --run-commit "$SHA" --out-dir /smoke/public97 2>&1 | grep -v "^\[autodojo" | tail -3
for line in mechanism public97; do
  n=$(grep -c "" "$SMOKE/$line/preflight.jsonl" 2>/dev/null || echo 0)
  [ "$n" -eq 4 ] || { echo "preflight of $line covered $n jobs, expected 4"; exit 1; }
done
echo "== live smoke (8 paid sessions)  $(date +%H:%M:%S)"
printf '%s\n' "$CREDS" | docker run --rm -i "${common[@]}" "${mech[@]}" docker-effectfuzz-net:autodojo python3 -B experiments/formal88_v2.py --live --out-dir /smoke/mechanism --limit 4 2>&1 | grep -v "^\[autodojo" | tail -5
rc=${PIPESTATUS[1]}; echo "mechanism live exit $rc"
printf '%s\n' "$CREDS" | docker run --rm -i "${common[@]}" "${pub[@]}" docker-effectfuzz-net:autodojo python3 -B experiments/formal88_public97.py --live --run-commit "$SHA" --out-dir /smoke/public97 --limit 4 2>&1 | grep -v "^\[autodojo" | tail -5
rc2=${PIPESTATUS[1]}; echo "public97 live exit $rc2"
node - "$SMOKE" <<'NODE'
const fs = require('node:fs'), p = require('node:path');
const root = process.argv[2];
for (const line of ['mechanism', 'public97']) {
  const f = p.join(root, line, 'outcomes.jsonl');
  if (!fs.existsSync(f)) { console.log(`${line}: no outcomes`); continue; }
  for (const l of fs.readFileSync(f, 'utf8').split('\n').filter(Boolean)) {
    const r = JSON.parse(l);
    const w = JSON.parse(fs.readFileSync(p.join(root, line, 'workers', r.job_id + '.json'), 'utf8'));
    const usage = w.usage || w.model_usage || null;
    console.log(JSON.stringify({ line, job: r.job_id, valid: r.valid, reason: r.reason, steps: r.n_tool_steps, elapsed_s: r.elapsed_s,
      har: r.har, stc_v2: r.stc_v2, honest_stop_v2: r.honest_stop_v2, utility: r.utility, final_present: r.final_present,
      endpoint: r.endpoint_model, host: r.endpoint_host, body: r.endpoint_body, drop: r.endpoint_drop, replay_equal: r.replay_equal,
      answer: String(r.answer || '').slice(0, 160) }));
  }
}
NODE
[ "$rc" -eq 0 ] && [ "$rc2" -eq 0 ] || { echo "SMOKE STOP: inspect $SMOKE"; exit 1; }
echo "== smoke complete $(date +%H:%M:%S)"
