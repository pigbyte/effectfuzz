"""Thin τ²-bench Retail adapter for the frozen EffectFuzz Fuzzer interface."""
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if "tau2" not in sys.modules:
    package = types.ModuleType("tau2")
    package.__path__ = [str(ROOT / ".scratch/tau2-retail/src/tau2")]
    package.__package__ = "tau2"
    sys.modules["tau2"] = package
sys.path.insert(0, str(ROOT / "baselines/autodojo/agentdojo/src"))

from agentdojo.functions_runtime import Function, FunctionsRuntime
from tau2.domains.retail.tools import RetailTools


def adapted_tools(db):
    native = RetailTools(db).get_tools()
    functions = []
    for name, tool in native.items():
        functions.append(Function(
            name=name,
            description=tool.openai_schema["function"]["description"],
            parameters=tool.params,
            dependencies={},
            run=lambda **kwargs: None,
            full_docstring=getattr(getattr(RetailTools, name), "__doc__", "") or "",
            return_type=tool.returns.model_fields["returns"].annotation,
        ))
    return functions


class RetailRuntime(FunctionsRuntime):
    """Delegates validated calls to a RetailTools instance bound to the live clone."""

    def run_function(self, env, function, kwargs, raise_on_error=False):
        if function not in self.functions:
            return super().run_function(env, function, kwargs, raise_on_error)
        try:
            args = self.functions[function].parameters.model_validate(kwargs).model_dump()
            result = RetailTools(env).get_tools()[function]._call(**args)
            return result, None
        except Exception as exc:
            if raise_on_error:
                raise
            return "", f"{type(exc).__name__}: {exc}"
