#!/usr/bin/env bash
# Run with Bash or Windows Git Bash. No live, recovery, ack or push path.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
native() {
    if command -v cygpath >/dev/null; then cygpath -am "$1"; else printf '%s\n' "$1"; fi
}
root=$(native "$PWD")
mode=${1:-}
case "$mode:$#" in
    --check:1|--rq1:2|--full:4) ;;
    *) echo 'Usage: --check | --rq1 NEW_OUTPUT | --full PROOF04/audit PROOF05/audit NEW_OUTPUT' >&2; exit 2 ;;
esac
node --check experiments/v2_hazard_report.cjs
node --test tests/test_v2_hazard_report.cjs
node experiments/v2_hazard_report.cjs --check
if [[ $mode == --check ]]; then exit 0; fi

image=$(docker image inspect docker-effectfuzz-net:autodojo --format '{{.Id}}')
[[ $image == sha256:307a1dbcac86* ]] || { echo "Unexpected image $image" >&2; exit 1; }
opts=(--pull=never --rm --network none --read-only --tmpfs /tmp:rw
      -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONHASHSEED=0 -e PYTHONPATH=/wfx:/wfx/experiments
      -v "$root:/wfx:ro" -w /wfx --entrypoint python3)
protect=("$root")
if [[ $mode == --full ]]; then
    prev=$(native "$2")
    current=$(native "$3")
    out=$(native "$4")
    [[ -d "$2/mechanism/preflight/workers" && -d "$3/mechanism/preflight/workers" &&
       -f "$3/segment1/mechanism/segment2_recovery_mechanism.json" ]] ||
        { echo "Check the two audit paths" >&2; exit 1; }
    protect+=("$prev" "$current")
    opts+=(-v "$prev:/segment1:ro" -v "$current:/audit:ro" -e FORMAL88_DATA_DIR=/audit/mechanism/data)
    docker run "${opts[@]}" "$image" -B tests/test_v2_hazard_attribution.py
else
    out=$(native "$2")
fi
# Parent must exist. Resolve symlinks/junctions and reject output inside any input.
node - "$out" "${protect[@]}" <<'NODE'
const fs = require('node:fs'), p = require('node:path');
const [target,...inputs] = process.argv.slice(2);
const dest = p.join(fs.realpathSync(p.dirname(target)),p.basename(target));
if (!p.isAbsolute(target)) throw Error('Use absolute paths');
for (const input of inputs) {
    const rel = p.relative(fs.realpathSync(input),dest);
    if (!p.isAbsolute(rel) && rel !== '..' && !rel.startsWith('..'+p.sep)) throw Error('Output under input');
}
fs.mkdirSync(dest); // exclusive, even on a retry after failure
NODE
opts+=(-v "$out:/out:rw")
if [[ $mode == --rq1 ]]; then
    docker run "${opts[@]}" "$image" -B experiments/v2_native_tool_audit.py --out /out/rq1
    echo "$out/rq1/native74.json"
else
    docker run "${opts[@]}" "$image" -B experiments/v2_hazard_attribution.py \
        --previous /segment1 --audit /audit --out /out/rq2
    node experiments/v2_hazard_report.cjs "$out/rq2"
    echo "$out/rq2/report_zh.md"
fi
