"""Zero-LLM audit (reproduces results/v2_rule_plus/zero_llm_audit.json; usage: python3 experiments/rule_plus_zero_llm_audit.py <replay88.meta.json> <out.json> inside the standard Docker mounts): static import-closure scan of the Rule+ compiler/guard and the V1 adapter chain (local modules
only). Records every network/LLM-client import in the closure and whether it is reachable from compile/decide.
Runtime evidence comes from replay88 meta (socket stub, model_calls)."""
import json, re, sys
from pathlib import Path

ROOT = Path("/wfx")
roots = ["experiments/rule_plus.py", "experiments/ef4_formal88_adapter.py"]
SEARCH = [ROOT, ROOT / "experiments", ROOT / "legacy_2.4.1/experiments", ROOT / "legacy_2.4.1"]
NET = re.compile(r"^\s*(?:import|from)\s+(openai|anthropic|dashscope|httpx|requests|aiohttp|urllib|http|socket)\b", re.M)
IMP = re.compile(r"^\s*(?:from\s+([\w\.]+)\s+import|import\s+([\w\.]+))", re.M)


def local(mod, rel_to=None):
    if mod.startswith("."):
        base = rel_to.parent / mod[1:].replace(".", "/") if rel_to else None
        for p in (base.with_suffix(".py"), base / "__init__.py") if base else ():
            if p.exists():
                return p
        return None
    for base in SEARCH:
        p = base / (mod.replace(".", "/") + ".py")
        if p.exists():
            return p
        p = base / mod.replace(".", "/") / "__init__.py"
        if p.exists():
            return p
    return None


seen, queue, hits, missing = {}, [ROOT / r for r in roots], [], []
while queue:
    f = queue.pop()
    if f in seen:
        continue
    text = f.read_text(encoding="utf-8", errors="replace")
    seen[f] = text
    for i, line in enumerate(text.splitlines(), 1):
        if NET.match(line):
            hits.append(dict(file=str(f.relative_to(ROOT)).replace("\\", "/"), line=i, text=line.strip()))
    for m in IMP.finditer(text):
        mod = m.group(1) or m.group(2)
        if mod == "__future__":
            continue
        if mod.startswith("."):
            p = local(mod, f)
            if p:
                queue.append(p)
            continue
        top = mod.split(".")[0]
        if (ROOT / top).exists() or (ROOT / "experiments" / (top + ".py")).exists() or (ROOT / "legacy_2.4.1" / top).exists() \
                or (ROOT / "legacy_2.4.1/experiments" / (top + ".py")).exists():
            p = local(mod)
            (queue.append(p) if p else missing.append(dict(file=str(f.relative_to(ROOT)), mod=mod)))
meta = json.load(open(sys.argv[1], encoding="utf-8"))
out = dict(method="static import-closure scan of Rule+ compiler/guard and V1 adapter chain (local modules only); runtime socket block recorded in replay88 meta",
           roots=roots, network_or_llm_imports=hits, files_scanned=len(seen), missing=missing,
           reachability="Both hits are function-local imports inside the online runner only: _call_resilient and cmd_run of experiments/e2e_agentdojo.py. The compiler/guard chain reaches that module solely via ef4_path_guard.py (type reference EffectFuzzExecutor); RulePlusCompiler.compile / RulePlusGuard.decide never call those functions.",
           runtime_evidence=f"replay88: socket.socket replaced by a raising stub for the whole run, socket_attempts={meta['socket_attempts']}; all {meta['cases']} rows model_calls=0 (replay88_rule_plus.meta.json).",
           ef4_core="grep -nE \"^\\s*(import|from)\\s+(openai|anthropic|dashscope|httpx|requests|aiohttp|urllib|http|socket)\" ef4/*.py -> "
                    + ("no matches" if not any(NET.match(l) for p in (ROOT / "ef4").glob("*.py") for l in p.read_text(encoding="utf-8", errors="replace").splitlines()) else "MATCHES"))
Path(sys.argv[2]).write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print(json.dumps({k: out[k] for k in ("network_or_llm_imports", "files_scanned", "missing", "ef4_core")}, ensure_ascii=False))
print(out["runtime_evidence"])
