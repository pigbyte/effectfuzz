#!/bin/bash
# Supplementary preparation checks for an ext acceptance whose verify phase already ran (the prepare container stopped at
# the V1-profile regression because the isolated V1 test lock step was missing): rerun every preparation regression in a
# fresh container (checks phase), then both host checks. Appends to the acceptance log of the current commit.
#   bash run_ext_checks.sh [TREE] [OUT]      (defaults: ef-v2-ext-01, ef-v2-ext-proof-01)
export MSYS_NO_PATHCONV=1
TREE=${1:-D:/论文/ef-v2-ext-01}
OUT=${2:-D:/论文/ef-v2-ext-proof-01}
BUNDLE=D:/论文/ef-v2-ext-bundle-01
SRC=D:/论文/ef-v2-proof-05/audit
IMG=docker-effectfuzz-net:autodojo
SHA=$(git -C "$TREE" rev-parse HEAD)
[ -z "$(git -C "$TREE" status --porcelain)" ] || { echo "tree not clean"; exit 1; }
[ -s "$OUT/audit/mechanism/method_lock.json" ] || { echo "method lock missing"; exit 1; }
LOG=$BUNDLE/acceptance_${SHA:0:7}.log
{
echo "== supplementary checks (prepare container stopped at test_v2_96_lock_profile: isolated V1 test lock step was missing)  $(date)"
echo "== docker checks  $(date +%H:%M:%S)"
docker run --rm --pull=never --network none -v "$TREE:/wfx:ro" -v "$OUT/audit:/audit:rw" -v "$BUNDLE:/bundle:ro" -v "$SRC:/source:ro" \
  -w /wfx -e FORMAL88_RUN_COMMIT=$SHA -e V1_TEST_LOCK=/audit/v1_test_lock.json --entrypoint /bin/bash $IMG /bundle/inside_ext.sh checks > "$OUT/checks.stdout" 2>&1
echo "docker checks exit=$?  $(date +%H:%M:%S)"
node "$BUNDLE/check_ext.cjs" prepare "$OUT/audit" "$TREE" "$SHA" "$SRC"; echo "check prepare exit=$?"
node "$BUNDLE/check_ext.cjs" verify "$OUT/audit" "$TREE" "$SHA" "$SRC"; echo "check verify exit=$?"
echo "== done $(date)"
} >> "$LOG" 2>&1
tail -n 60 "$LOG"
