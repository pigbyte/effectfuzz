#!/bin/bash
# Continue an ext-model offline acceptance whose earlier phases already passed in the same proof root (prepare artifacts
# are deterministic and were host-checked ALL PASS): runs the listed phases exactly like run_ext_acceptance.sh (same
# container, mounts, env and host checks, abort on any failure) and appends to the acceptance log of the commit.
#   bash run_ext_continue.sh PHASES [TREE] [OUT]      e.g. bash run_ext_continue.sh "checks verify"
export MSYS_NO_PATHCONV=1
PHASES=${1:?phases}
TREE=${2:-D:/论文/ef-v2-ext-01}
OUT=${3:-D:/论文/ef-v2-ext-proof-01}
BUNDLE=D:/论文/ef-v2-ext-bundle-01
SRC=D:/论文/ef-v2-proof-05/audit
IMG=docker-effectfuzz-net:autodojo
SHA=$(git -C "$TREE" rev-parse HEAD)
[ -z "$(git -C "$TREE" status --porcelain)" ] || { echo "tree not clean"; exit 1; }
[ -e "$OUT/audit" ] || { echo "no proof root: $OUT"; exit 1; }
LOG=$BUNDLE/acceptance_${SHA:0:7}.log
{
echo "== continuation ($PHASES) after bundle fix: reuse the V1 test lock built by prepare  $(date)"
for phase in $PHASES; do
  echo "== docker $phase  $(date +%H:%M:%S)"
  docker run --rm --pull=never --network none -v "$TREE:/wfx:ro" -v "$OUT/audit:/audit:rw" -v "$BUNDLE:/bundle:ro" -v "$SRC:/source:ro" \
    -w /wfx -e FORMAL88_RUN_COMMIT=$SHA -e V1_TEST_LOCK=/audit/v1_test_lock.json --entrypoint /bin/bash $IMG /bundle/inside_ext.sh $phase > "$OUT/$phase.stdout" 2>&1
  dex=$?; echo "docker $phase exit=$dex  $(date +%H:%M:%S)"
  node "$BUNDLE/check_ext.cjs" $([[ "$phase" == checks ]] && echo prepare || echo $phase) "$OUT/audit" "$TREE" "$SHA" "$SRC"; cex=$?; echo "check $phase exit=$cex"
  if [[ $dex -ne 0 || $cex -ne 0 ]]; then echo "== aborted: $phase failed, later phases not run"; break; fi
done
echo "== done $(date)"
} >> "$LOG" 2>&1
tail -n 40 "$LOG"
