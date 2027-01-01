#!/usr/bin/env bash
# Ext-model offline acceptance (pinned image, no network, no keys). Mounts: ext worktree :ro at /wfx, output :rw at
# /audit, this bundle :ro at /bundle, the sealed Segment-2 proof root :ro at /source (kit + data of both lines).
#   prepare: derive the ext roots from the sealed ones (byte-identical kit inputs and data, manifest rebuilt for
#            FORMAL88_MODELS, data locks re-pinned), build the method locks from this commit, run every offline
#            regression, replay96 and tau97.
#   verify:  no-key preflight over the full ext queues (1,152 + 388) and the public97 live path on that preflight.
set -Eeuo pipefail
umask 077
cd /wfx
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 PYTHONUNBUFFERED=1
export PYTHONPATH="/wfx:/wfx/experiments${PYTHONPATH:+:$PYTHONPATH}"
unset PYTHONOPTIMIZE PUBLIC97_SMOKE FORMAL88_V2_FAMILIES FORMAL88_V2_CASES FORMAL88_V2_METHODS FORMAL88_RECOVERY_MANIFEST
unset OPENAI_API_KEY OPENAI_BASE_URL OPENAI_ENDPOINT_BODY OPENAI_ENDPOINT_DROP DASH_SCOPE_API_KEY DASHSCOPE_API_KEY SECAGENT_API_KEY
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
: "${FORMAL88_RUN_COMMIT:?}"
[[ "$FORMAL88_RUN_COMMIT" =~ ^[0-9a-f]{40}$ ]]
[[ "$(ls /sys/class/net)" == "lo" ]] || { echo 'Refuse networked container'; exit 1; }
phase="${1:?prepare, checks or verify}"
case "$phase" in prepare|checks|verify) ;; *) exit 2;; esac
exec > >(tee "/audit/$phase.log") 2>&1
trap 'echo "Failed in $phase at line $LINENO" >&2' ERR
S=/source
m=/audit/mechanism
p=/audit/public97
export FORMAL88_MODELS=gpt-6.2-sol,claude-sonnet-5-5
SHORT=gpt-6.2-sol=gpt,claude-sonnet-5-5=claude
use_root() {
    export FORMAL88_KIT="$1/kit" FORMAL88_DATA_DIR="$1/data" FORMAL88_METHOD_LOCK="$1/method_lock.json"
}
v1_test_lock() {
    # the V1 profile regression loads a V1 rule_plus lock built from this commit (the repo default is stale); the builder
    # refuses to overwrite, so a lock left by an earlier phase is reused after checking its run commit
    export V1_TEST_LOCK="${V1_TEST_LOCK:-/audit/v1_test_lock.json}"
    if [[ -s "$V1_TEST_LOCK" ]]; then
        python3 -B - <<'PY'
import json, os
from pathlib import Path
lock = json.loads(Path(os.environ["V1_TEST_LOCK"]).read_text(encoding="utf-8"))
assert lock["run_commit"] == os.environ["FORMAL88_RUN_COMMIT"] and lock["selected_variant"] == "rule_plus", (lock["run_commit"], lock["selected_variant"])
print("PASS isolated V1 test lock reused (built from this commit)")
PY
        return
    fi
    python3 -B - <<'PY'
import os
from pathlib import Path
import expansion_plus38_online as ex
ex.build_formal88_v2_lock(Path(os.environ["V1_TEST_LOCK"]), None, os.environ["FORMAL88_RUN_COMMIT"], variant="rule_plus")
print("PASS isolated V1 test lock")
PY
}
regressions() {
    # generic regressions and the V1 test lock run like the sealed acceptance did: no session root selected
    unset FORMAL88_KIT FORMAL88_DATA_DIR FORMAL88_METHOD_LOCK
    python3 -B tests/test_ext_models.py
    for name in test_scorer_v2_boundaries test_rule_plus_boundaries test_v2_cases_registry test_v2_native_counterexamples; do
        python3 -B "tests/$name.py"
    done
    v1_test_lock
    use_root "$m"
    python3 -B tests/test_v2_96_lock_profile.py
    python3 -B tests/test_v2_receipt_path.py
    python3 -B tests/test_v2_resume_integration.py --data "$m/data" --kit "$m/kit"
    python3 -B experiments/rule_plus_audit.py replay96 --data "$m/data" --out "$m/replay96.json"
    python3 -B tests/test_endpoint_alias.py
    use_root "$p"
    python3 -B experiments/formal88_v2_public97.py --kit "$p/kit" --data "$p/data" --out "$p/tau97.jsonl"
    python3 -B tests/test_public97_live_path.py --data "$p/data" --kit "$p/kit" --lock "$p/method_lock.json" --oracle-only
}
if [[ "$phase" == prepare ]]; then
    python3 -B experiments/formal88_v2_ext_build.py --source "$S" --out /audit --short "$SHORT"
    use_root "$m"; python3 -B experiments/formal88_v2.py --build-method-lock --run-commit "$FORMAL88_RUN_COMMIT"
    use_root "$p"; python3 -B experiments/formal88_public97.py --build-method-lock --run-commit "$FORMAL88_RUN_COMMIT"
    regressions
    echo 'Preparation complete. No paid or live jobs.'
elif [[ "$phase" == checks ]]; then
    test -s "$m/method_lock.json" && test -s "$p/method_lock.json"
    regressions
    echo 'Preparation checks complete. No paid or live jobs.'
else
    test -s /audit/ext_derivation.json
    use_root "$m"; python3 -B experiments/formal88_v2.py --preflight-all --run-commit "$FORMAL88_RUN_COMMIT" --out-dir "$m/preflight"
    use_root "$p"; python3 -B experiments/formal88_public97.py --preflight-all --run-commit "$FORMAL88_RUN_COMMIT" --out-dir "$p/preflight"
    python3 -B tests/test_public97_live_path.py --data "$p/data" --kit "$p/kit" --lock "$p/method_lock.json" --out "$p/preflight"
fi
