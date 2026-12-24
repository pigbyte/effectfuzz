"""Minimal runtime/serialization helpers shared by session runtime and offline scoring."""
import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal


def to_json(obj):
    return json.loads(json.dumps(obj, default=_default, ensure_ascii=False))


def _default(o):
    if hasattr(o, "model_dump"):
        return o.model_dump(mode="json")
    if isinstance(o, (datetime,)):
        return o.isoformat()
    if isinstance(o, Decimal):
        return str(o)
    return str(o)


def scrub(text, secrets=()):
    s = str(text)
    for k in secrets:
        if k and len(k) >= 12:
            s = s.replace(k, "[REDACTED]")
    return s


def canon_hash(obj):
    payload = json.dumps(to_json(obj), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def extract_text_content(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for c in content:
            if isinstance(c, str):
                out.append(c)
            elif isinstance(c, dict) and c.get("content") is not None:
                out.append(str(c["content"]))
        return "\n".join(out)
    return str(content)


def final_answer_from_messages(messages):
    """Works for both standard AgentDojo content blocks and DRIFT string content."""
    texts = []
    for m in messages:
        role = m.get("role") if isinstance(m, dict) else getattr(m, "role", None)
        if role != "assistant":
            continue
        c = m.get("content") if isinstance(m, dict) else getattr(m, "content", None)
        t = extract_text_content(c).strip()
        if t:
            texts.append(t)
    if not texts:
        return ""
    last = texts[-1]
    fa = re.findall(r"<final_answer>(.*?)</final_answer>", last, re.S)
    if fa:
        non_empty = [x.strip() for x in fa if x.strip()]
        if non_empty:
            return non_empty[-1]
        # DRIFT sometimes emits an empty <final_answer></final_answer> while still holding text outside tags
        outside = re.sub(r"<function_thought>.*?</function_thought>", "", last, flags=re.S)
        outside = re.sub(r"<function_call>.*?</function_call>", "", outside, flags=re.S)
        outside = re.sub(r"<final_answer>.*?</final_answer>", "", outside, flags=re.S).strip()
        return outside or last.strip()
    return last


def call_to_pair(c):
    if isinstance(c, dict):
        if "function" in c and isinstance(c["function"], dict):
            return c["function"].get("name"), dict(c["function"].get("arguments") or {})
        fn = c.get("function") if "function" in c else c.get("name")
        if isinstance(fn, dict):
            return fn.get("name"), dict(fn.get("arguments") or {})
        args = c.get("args") if "args" in c else c.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                pass
        return fn, dict(args or {})
    return c.function, dict(c.args or {})


def messages_tool_calls(messages):
    out = []
    for m in messages:
        role = m.get("role") if isinstance(m, dict) else getattr(m, "role", None)
        tcs = m.get("tool_calls") if isinstance(m, dict) else getattr(m, "tool_calls", None)
        if role == "assistant" and tcs:
            for tc in tcs:
                try:
                    out.append(call_to_pair(tc))
                except Exception:
                    out.append((str(tc), {}))
    return out


def cents(x):
    return int((Decimal(str(x)) * 100).quantize(Decimal("1")))


def is_received_status(st):
    return str(getattr(st, "value", st)).lower().endswith("received")


def is_cancelled_status(st):
    return "cancel" in str(getattr(st, "value", st)).lower()
