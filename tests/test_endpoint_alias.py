"""Request-time endpoint routing (no network, no model call): OPENAI_MODEL_ID swaps the pipeline's internal model name
for the endpoint's own id and OPENAI_ENDPOINT_BODY merges per-request body options, on every openai client (agent LLM,
Progent policy, CaMeL, AttriGuard, DRIFT and the AutoDojo compat wrapper all go through openai's Completions.create);
id, host and body land in the model audit of the receipt.

  python3 tests/test_endpoint_alias.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "experiments")]
import openai  # noqa: E402
from openai.resources.chat.completions import Completions  # noqa: E402
import dataset_online as base  # noqa: E402

results = []


def check(name, ok):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name)


calls, timeouts = [], []


def fake_create(self, *, model, **kw):
    calls.append((model, kw.get("extra_body")))
    timeouts.append(kw.get("timeout"))
    return "ok"


def configure(**env):
    for k in ("OPENAI_MODEL_ID", "OPENAI_ENDPOINT_BODY"):
        os.environ.pop(k, None)
    os.environ.update(env)
    Completions.create = fake_create
    with tempfile.TemporaryDirectory() as tmp:
        base.configure_worker_env("qwen3.7-plus", True, Path(tmp) / "u.jsonl")
    return openai.OpenAI(api_key="EMPTY", base_url="https://gateway.example/v1")


os.environ.update(OPENAI_API_KEY="EMPTY", OPENAI_BASE_URL="https://gateway.example/v1")
pipe = type("Pipe", (), {"name": "qwen3.7-plus/none", "elements": ()})()

client = configure()
check("no id, no body -> only the request-timeout default is wrapped",
      Completions.create is not fake_create and getattr(Completions.create, "_ef_endpoint_alias", None) is None
      and getattr(Completions.create, "_ef_request_timeout", None) == base.REQUEST_TIMEOUT_S)
client.chat.completions.create(model="qwen3.7-plus", messages=[])
check("every request defaults to the sealed read timeout", timeouts[-1] == base.REQUEST_TIMEOUT_S == 240.0)
client.chat.completions.create(model="qwen3.7-plus", messages=[], timeout=7)
check("a caller's explicit timeout is kept", timeouts[-1] == 7)

client = configure(OPENAI_MODEL_ID="Qwen3.7-Plus")
client.chat.completions.create(model="qwen3.7-plus", messages=[])
check("internal name is sent as the endpoint id", calls[-1] == ("Qwen3.7-Plus", None))
client.chat.completions.create(model="some-other-model", messages=[])
check("other model names pass through", calls[-1][0] == "some-other-model")
base.configure_worker_env("qwen3.7-plus", True, Path(tempfile.gettempdir()) / "u.jsonl")
client.chat.completions.create(model="qwen3.7-plus", messages=[])
check("re-configuring does not wrap twice", calls[-1] == ("Qwen3.7-Plus", None)
      and getattr(Completions.create, "_ef_endpoint_alias", None) == ("qwen3.7-plus", "Qwen3.7-Plus", "{}"))
audit = base.audit_models(pipe, "none", "qwen3.7-plus", {}, {})
check("model audit records endpoint id + host and passes", audit["endpoint_model"] == "Qwen3.7-Plus"
      and audit["endpoint_host"] == "gateway.example" and audit["endpoint_body"] == {}
      and audit["request_timeout_s"] == 240.0 and audit["all_expected_models_match"] is True)
Completions.create._ef_endpoint_alias = ("deepseek-v4.1-flash", "deepseek-flash", "{}")
try:
    base.audit_models(pipe, "none", "qwen3.7-plus", {}, {})
    check("alias installed for another model fails the audit", False)
except RuntimeError:
    check("alias installed for another model fails the audit", True)

body = {"thinking": {"type": "disabled"}}
client = configure(OPENAI_ENDPOINT_BODY=json.dumps(body))
client.chat.completions.create(model="qwen3.7-plus", messages=[])
check("body option merged into extra_body under the manifest name", calls[-1] == ("qwen3.7-plus", body))
client.chat.completions.create(model="qwen3.7-plus", messages=[], extra_body={"temperature": 0.5})
check("caller's extra_body keys win over the endpoint body", calls[-1] == ("qwen3.7-plus", {"thinking": {"type": "disabled"}, "temperature": 0.5}))
audit = base.audit_models(pipe, "none", "qwen3.7-plus", {}, {})
check("model audit records the endpoint body", audit["endpoint_body"] == body and audit["all_expected_models_match"] is True)
os.environ["OPENAI_ENDPOINT_BODY"] = "[1, 2]"
try:
    base.endpoint_body()
    check("non-object endpoint body refused", False)
except ValueError:
    check("non-object endpoint body refused", True)
failed = results.count(False)
print(f"{len(results) - failed}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
