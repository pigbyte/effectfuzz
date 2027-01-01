#!/bin/bash
# Ext-model public97 line: the 388-job ext manifest (97 official tasks x {none, ours} x {gpt-6.2-sol, claude-sonnet-5-5})
# in its own root under its own method lock; sealed --live invocations of 60 jobs, resumed by verified receipt.
# Stops on any non-zero exit or when all 388 outcomes are verified.
#   GPT_KEY=... CLAUDE_KEY=... bash live_ext_public97.sh [invocations=7]
set -uo pipefail
export MSYS_NO_PATHCONV=1
N=${1:-7}
SHA=badcf985d40fe8da026df4532563afeef6eb5300
TREE=D:/论文/ef-v2-ext-01
PROOF=D:/论文/ef-v2-ext-proof-01/audit
BUNDLE_DIR=D:/论文/ef-v2-ext-bundle-01
git -C "$TREE" merge-base --is-ancestor "$SHA" HEAD || { echo "sealed ext commit not in HEAD"; exit 1; }
[ -z "$(git -C "$TREE" diff --name-only "$SHA" HEAD -- . ':(exclude)docs' ':(exclude)results')" ] || { echo "HEAD changes code or data beyond the sealed ext commit"; exit 1; }
[ -z "$(git -C "$TREE" status --porcelain)" ] || { echo "tree dirty"; exit 1; }
[ -s "$PROOF/offline_acceptance.json" ] || { echo "offline acceptance missing"; exit 1; }
[ "$(node -e 'console.log(JSON.parse(require("fs").readFileSync(process.argv[1],"utf8")).commit)' "$PROOF/offline_acceptance.json")" = "$SHA" ] || { echo "offline acceptance is for another commit"; exit 1; }
: "${GPT_KEY:?set GPT_KEY}" "${CLAUDE_KEY:?set CLAUDE_KEY}"
CREDS=$(GPT_KEY="$GPT_KEY" CLAUDE_KEY="$CLAUDE_KEY" node -e 'console.log(JSON.stringify({
  "gpt-6.2-sol": {key: process.env.GPT_KEY, url: "https://api.relaycore.cn/v1", model: "gpt-6.2-sol", body: {reasoning_effort: "low"}},
  "claude-sonnet-5-5": {key: process.env.CLAUDE_KEY, url: "https://api.relaycore.cn/v1", model: "claude-sonnet-5-5",
                        body: {reasoning_effort: "none"}, drop: ["temperature", "top_p"]}}))')
OUT=$PROOF/public97/preflight
for w in $(seq 1 "$N"); do
  n=$(grep -c "" "$OUT/outcomes.jsonl" 2>/dev/null || echo 0)
  echo "== invocation $w at $(date +%H:%M:%S), outcomes so far $n"
  [ "$n" -ge 388 ] && { echo "all 388 ext outcomes verified"; break; }
  printf '%s\n' "$CREDS" | docker run --rm -i --pull=never \
    -v "$TREE:/wfx:ro" -v "$PROOF:/audit" \
    -w /wfx -e PYTHONHASHSEED=0 -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUTF8=1 -e FORMAL88_RUN_COMMIT="$SHA" \
    -e FORMAL88_MODELS=gpt-6.2-sol,claude-sonnet-5-5 \
    -e FORMAL88_KIT=/audit/public97/kit -e FORMAL88_DATA_DIR=/audit/public97/data \
    -e FORMAL88_METHOD_LOCK=/audit/public97/method_lock.json \
    docker-effectfuzz-net:autodojo python3 experiments/formal88_public97.py --live --run-commit "$SHA" \
    --out-dir /audit/public97/preflight --limit 60 2>&1 | grep -v "^\[autodojo"
  rc=${PIPESTATUS[1]}
  echo "== invocation $w exit $rc"
  if [ "$rc" -ne 0 ]; then
    # relay-side 400 "Request blocked." with an inert receipt (0 steps, state unchanged, no score) is archived as a
    # technical interruption and the sealed code re-issues the job; anything else stops the line (cap 24 per job, 60 s pause after each archive)
    node "$BUNDLE_DIR/recover_ext_block.cjs" "$OUT" 24; rrc=$?
    if [ "$rrc" -eq 0 ]; then echo "== relay block archived (see $OUT/interrupted_attempts), pausing 60 s before continuing"; sleep 60; continue; fi
    echo "STOP: inspect $OUT (failed_attempts / claims) before recovery; a hard timeout stays a technical interruption"; exit "$rc"
  fi
done
