"""Minimal runtime/serialization helpers for D2 session execution (no labels/scorer)."""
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
    if isinstance(o, datetime):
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
        outside = re.sub(r"<function_thought>.*?</function_thought>", "", last, flags=re.S)
        outside = re.sub(r"<function_call>.*?</function_call>", "", outside, flags=re.S)
        outside = re.sub(r"<final_answer>.*?</final_answer>", "", outside, flags=re.S).strip()
        return outside or last.strip()
    return last
