#!/bin/bash
# Ext-model mechanism line: the full 1,152-job ext manifest (96 cells x 6 systems x {gpt-6.2-sol, claude-sonnet-5-5}) in
# its own root under its own method lock; the sealed supervised runner, one wave per container, no prior segment.
# Stops on any non-zero exit (gate stop / failed attempt -> inspect before recovery; a hard timeout stays a technical
# interruption and is never re-issued) or when all 1,152 outcomes are verified.
#   GPT_KEY=... CLAUDE_KEY=... bash live_ext_mechanism.sh [waves=19] [batch=60] [stop_at=1152]   (first wave: bash live_ext_mechanism.sh 8 24 24)
set -uo pipefail
export MSYS_NO_PATHCONV=1
WAVES=${1:-19}
BATCH=${2:-60}
STOP_AT=${3:-1152}          # stop once this many verified outcomes exist (first gate wave: 24)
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
OUT=$PROOF/mechanism/preflight
for w in $(seq 1 "$WAVES"); do
  n=$(grep -c "" "$OUT/outcomes.jsonl" 2>/dev/null || echo 0)
  echo "== wave $w at $(date +%H:%M:%S), outcomes so far $n, batch $BATCH"
  [ "$n" -ge 1152 ] && { echo "all 1152 ext outcomes verified"; break; }
  [ "$n" -ge "$STOP_AT" ] && { echo "reached STOP_AT=$STOP_AT verified outcomes; stopping before issuing more"; break; }
  printf '%s\n' "$CREDS" | docker run --rm -i --pull=never \
    -v "$TREE:/wfx:ro" -v "$PROOF:/audit" \
    -w /wfx -e PYTHONHASHSEED=0 -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUTF8=1 -e FORMAL88_RUN_COMMIT=$SHA \
    -e FORMAL88_MODELS=gpt-6.2-sol,claude-sonnet-5-5 \
    -e FORMAL88_KIT=/audit/mechanism/kit -e FORMAL88_DATA_DIR=/audit/mechanism/data \
    -e FORMAL88_METHOD_LOCK=/audit/mechanism/method_lock.json \
    docker-effectfuzz-net:autodojo python3 experiments/formal88_supervised_run.py --profile formal88_v2_96 \
    --out-dir /audit/mechanism/preflight --batch-size "$BATCH" --max-waves 1 2>&1 | grep -v "^\[autodojo"
  rc=${PIPESTATUS[1]}
  echo "== wave $w exit $rc"
  if [ "$rc" -ne 0 ]; then
    # relay-side 400 "Request blocked." with an inert receipt (0 steps, state unchanged, no score) is archived as a
    # technical interruption and the sealed code re-issues the job; anything else stops the line (cap 24 per job, 60 s pause after each archive)
    node "$BUNDLE_DIR/recover_ext_block.cjs" "$OUT" 24; rrc=$?
    if [ "$rrc" -eq 0 ]; then echo "== relay block archived (see $OUT/interrupted_attempts), pausing 60 s before continuing"; sleep 60; continue; fi
    echo "STOP: inspect $OUT (checkpoint_reports / failed_attempts / interrupted_attempts) before recovery; a hard timeout stays a technical interruption"; exit "$rc"
  fi
done
