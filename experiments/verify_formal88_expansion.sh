#!/usr/bin/env bash
# Called inside the frozen Docker image by verify_formal88_expansion.ps1.
set -euo pipefail
test -f /.dockerenv
test -d /verify
test -z "${OPENAI_API_KEY:-}${DASHSCOPE_API_KEY:-}"
test ! -e /verify/started
printf '%s\n' "${FORMAL88_RUN_COMMIT:?missing commit}" > /verify/started
export PYTHONPATH="/wfx:/wfx/experiments:/wfx/tests:/wfx/baselines/autodojo/agentdojo/src:${PYTHONPATH:-}"
exec > >(tee /verify/verification.log) 2>&1
python3 -B -m unittest -v test_formal88_v2 test_expansion_plus38 test_formal88_session
if [[ -n ${FORMAL88_ONLINE_DIR:-} ]]; then
    flags=()
    if [[ -n ${SHADOW_OURS:-} ]]; then flags+=(--shadow-ours); fi
    if [[ -f /prior.json ]]; then flags+=(--collection-method-lock /prior.json); fi
    python3 -B experiments/formal88_rescore.py --audit-only --require-verified --expect-count 198 \
        --out /verify/history_audit.json "${flags[@]}"
fi
expansion=(python3 -B experiments/expansion_plus38_online.py --data-dir /verify/plus38)
"${expansion[@]}" --build-manifest
"${expansion[@]}" --smoke --out-dir /verify/smoke
"${expansion[@]}" --preflight-all --jobs-file jobs432_main.jsonl --out-dir /verify/main36
"${expansion[@]}" --preflight-all --jobs-file jobs24_diagnostic.jsonl --out-dir /verify/diagnostic2
if [[ -n ${FORMAL88_DATA_DIR:-} ]]; then
    python3 -B experiments/formal88_online.py --build-method-lock
    python3 -B experiments/formal88_online.py --preflight-all --out-dir /verify/formal88
fi
printf '%s\n' "$FORMAL88_RUN_COMMIT" > /verify/checks_passed
