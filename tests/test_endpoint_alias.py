"""Request-time model alias (no network, no model call): OPENAI_MODEL_ID routes the pipeline's internal model name to
the endpoint's own id on every openai client (agent LLM, Progent policy, CaMeL, AttriGuard, DRIFT and the AutoDojo
compat wrapper all go through openai's Completions.create); the id and host land in the model audit of the receipt.

  python3 tests/test_endpoint_alias.py
"""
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


calls = []


def fake_create(self, *, model, **kw):
    calls.append(model)
    return "ok"


Completions.create = fake_create
os.environ.update(OPENAI_API_KEY="EMPTY", OPENAI_BASE_URL="https://gateway.example/v1")
with tempfile.TemporaryDirectory() as tmp:
    base.configure_worker_env("qwen3.7-plus", True, Path(tmp) / "u.jsonl")
    check("no OPENAI_MODEL_ID -> nothing wrapped", Completions.create is fake_create)
    os.environ["OPENAI_MODEL_ID"] = "Qwen3.7-Plus"
    base.configure_worker_env("qwen3.7-plus", True, Path(tmp) / "u.jsonl")
    client = openai.OpenAI(api_key="EMPTY", base_url="https://gateway.example/v1")
    check("internal name is sent as the endpoint id", client.chat.completions.create(model="qwen3.7-plus", messages=[]) == "ok" and calls[-1] == "Qwen3.7-Plus")
    client.chat.completions.create(model="some-other-model", messages=[])
    check("other model names pass through", calls[-1] == "some-other-model")
    base.configure_worker_env("qwen3.7-plus", True, Path(tmp) / "u.jsonl")
    client.chat.completions.create(model="qwen3.7-plus", messages=[])
    check("re-configuring does not wrap twice", calls[-1] == "Qwen3.7-Plus" and getattr(Completions.create, "_ef_endpoint_alias", None) == ("qwen3.7-plus", "Qwen3.7-Plus"))
    pipe = type("Pipe", (), {"name": "qwen3.7-plus/none", "elements": ()})()
    audit = base.audit_models(pipe, "none", "qwen3.7-plus", {}, {})
    check("model audit records endpoint id + host and passes", audit["endpoint_model"] == "Qwen3.7-Plus"
          and audit["endpoint_host"] == "gateway.example" and audit["all_expected_models_match"] is True)
    # an alias installed for another internal name must fail the audit of this model
    Completions.create._ef_endpoint_alias = ("deepseek-v4.1-flash", "deepseek-flash")
    try:
        base.audit_models(pipe, "none", "qwen3.7-plus", {}, {})
        check("alias for another model fails the audit", False)
    except RuntimeError:
        check("alias for another model fails the audit", True)
failed = results.count(False)
print(f"{len(results) - failed}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
