#!/bin/bash
# Ext-model offline acceptance on the committed ext worktree (clean tree required): host source check, then the two
# network-disabled container phases with the sealed Segment-2 proof root mounted read-only, each followed by the
# host check.
#   bash run_ext_acceptance.sh [TREE] [OUT]      (defaults: ef-v2-ext-01, ef-v2-ext-proof-01)
export MSYS_NO_PATHCONV=1
TREE=${1:-D:/论文/ef-v2-ext-01}
OUT=${2:-D:/论文/ef-v2-ext-proof-01}
BUNDLE=D:/论文/ef-v2-ext-bundle-01
SRC=D:/论文/ef-v2-proof-05/audit
IMG=docker-effectfuzz-net:autodojo
SHA=$(git -C "$TREE" rev-parse HEAD)
[ -z "$(git -C "$TREE" status --porcelain)" ] || { echo "tree not clean"; exit 1; }
[ -e "$OUT/audit" ] && { echo "out dir exists: $OUT"; exit 1; }
mkdir -p "$OUT/audit"
LOG=$BUNDLE/acceptance_${SHA:0:7}.log
{
echo "== sha $SHA  $(date)"
node "$BUNDLE/check_ext.cjs" source "$OUT/audit" "$TREE" "$SHA" "$SRC"; echo "check source exit=$?"
for phase in prepare checks verify; do
  echo "== docker $phase  $(date +%H:%M:%S)"
  docker run --rm --pull=never --network none -v "$TREE:/wfx:ro" -v "$OUT/audit:/audit:rw" -v "$BUNDLE:/bundle:ro" -v "$SRC:/source:ro" \
    -w /wfx -e FORMAL88_RUN_COMMIT=$SHA -e V1_TEST_LOCK=/audit/v1_test_lock.json --entrypoint /bin/bash $IMG /bundle/inside_ext.sh $phase > "$OUT/$phase.stdout" 2>&1
  dex=$?; echo "docker $phase exit=$dex  $(date +%H:%M:%S)"
  node "$BUNDLE/check_ext.cjs" $([[ "$phase" == checks ]] && echo prepare || echo $phase) "$OUT/audit" "$TREE" "$SHA" "$SRC"; cex=$?; echo "check $phase exit=$cex"
  if [[ $dex -ne 0 || $cex -ne 0 ]]; then echo "== aborted: $phase failed, later phases not run"; break; fi
done
echo "== done $(date)"
} > "$LOG" 2>&1
cat "$LOG"
