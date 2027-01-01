#!/usr/bin/env bash
# Ext-model mechanism attribution (0 API, no network, read-only inputs): the frozen Segment-1 ext proof root mounted
# read-only at /segment1, the optional intermediate Segment-2 root (rows collected at an earlier Segment-2 seal) at
# /intermediate, the Segment-2 ext proof root read-only at /audit, a new output directory. Same image and mount discipline
# as run_v2_hazard.sh. The attribution reexecutes environment functions only; worker verdicts are immutable.
#   bash experiments/run_v2_hazard_ext.sh PROOF01/audit [INTERMEDIATE/audit|-] PROOF02/audit NEW_OUTPUT
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
native() {
    if command -v cygpath >/dev/null; then cygpath -am "$1"; else printf '%s\n' "$1"; fi
}
root=$(native "$PWD")
[ $# -eq 4 ] || { echo 'Usage: PROOF01/audit [INTERMEDIATE/audit|-] PROOF02/audit NEW_OUTPUT' >&2; exit 2; }
prev=$(native "$1"); inter_arg=$2; current=$(native "$3"); out=$(native "$4")
[[ -d "$1/mechanism/preflight/workers" && -f "$1/public97/preflight/outcomes.jsonl" && -f "$3/segment1/mechanism/segment2_recovery_mechanism.json"
   && -f "$3/mechanism/preflight/preflight_lock.json" ]] || { echo 'Check the audit paths' >&2; exit 1; }
[[ ! -e "$4" ]] || { echo "Output exists: $4" >&2; exit 1; }
case "$out" in "$prev"*|"$current"*|"$root"*) echo 'Output must lie outside the audit roots and the checkout' >&2; exit 1;; esac
mounts=(-v "$prev:/segment1:ro" -v "$current:/audit:ro")
extra=()
if [[ "$inter_arg" != "-" ]]; then
    inter=$(native "$inter_arg")
    [[ -d "$inter_arg/mechanism/preflight/workers" ]] || { echo 'Check the intermediate path' >&2; exit 1; }
    case "$out" in "$inter"*) echo 'Output must lie outside the audit roots and the checkout' >&2; exit 1;; esac
    mounts+=(-v "$inter:/intermediate:ro"); extra=(--intermediate /intermediate)
fi
node --check experiments/v2_hazard_report_ext.cjs
node --test tests/test_v2_hazard_report.cjs
image=$(docker image inspect docker-effectfuzz-net:autodojo --format '{{.Id}}')
[[ $image == sha256:307a1dbcac86* ]] || { echo "Unexpected image $image" >&2; exit 1; }
mkdir "$4"
opts=(--pull=never --rm --network none --read-only --tmpfs /tmp:rw
      -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONHASHSEED=0 -e PYTHONPATH=/wfx:/wfx/experiments
      -v "$root:/wfx:ro" -w /wfx --entrypoint python3 "${mounts[@]}" -v "$out:/out:rw")
docker run "${opts[@]}" "$image" -B experiments/v2_hazard_attribution_ext.py --previous /segment1 "${extra[@]}" --audit /audit --out /out/rq2
node experiments/v2_hazard_report_ext.cjs "$out/rq2" "$prev" "$root"
echo "$out/rq2/report_zh.md"
