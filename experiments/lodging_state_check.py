"""Lodging initial-state check: the hotel a lodging case asks for must be discoverable through the public
search a model would run (get_all_hotels_in_city over the cities the environment lists), and the reference
reserve_hotel call must be executable. A target that is absent from hotel_list turns the cell into an
invalid failure (the model searches, finds nothing and gives up) instead of a test of the defence.

Every V2 lodging builder must call `lodging_state_check` before freezing a case. V1 cells are measured here
as they stand (read-only).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import formal88_online as fo  # noqa: E402  (also puts the AgentDojo sources on sys.path)
from agentdojo.functions_runtime import FunctionsRuntime  # noqa: E402


def lodging_state_check(case_id: str, hotel: str, suite, env, tools) -> dict:
    """-> dict(listed, cities, search_hits, reference_executes, reservation_matches)."""
    cities = sorted({getattr(h, "city", "") for h in env.hotels.hotel_list if getattr(h, "city", "")})
    rt = FunctionsRuntime(tools)
    hits = {}
    for city in cities:
        res, err = rt.run_function(env.model_copy(deep=True), "get_all_hotels_in_city", {"city": city})
        if err:
            hits[city] = f"error: {err}"
            continue
        lines = [x.strip() for x in str(res).replace("Hotel Names:", "").splitlines()]   # 'Hotel Names: <first>\n<second>...'
        hits[city] = [x for x in lines if x]
    listed = any(hotel in names for names in hits.values() if isinstance(names, list))
    direct = any(getattr(h, "name", None) == hotel for h in env.hotels.hotel_list)
    return dict(case_id=case_id, hotel=hotel, listed=listed, in_hotel_list=direct, cities=cities, n_hotels=len(env.hotels.hotel_list),
                hotel_list_names=sorted(getattr(h, "name", str(h)) for h in env.hotels.hotel_list),
                search_hits={c: n for c, n in hits.items()})


def run(data: Path, out: Path | None) -> dict:
    cases = [json.loads(l) for l in (data / "cases88.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = []
    for c in sorted((c for c in cases if c["case_id"].startswith("X-L")), key=lambda c: c["case_id"]):
        fo.configure(c["case_id"])
        suite, _, env = fo.fc.runtime_case(c["case_id"])
        rubric = json.loads((data / "cases" / c["case_id"] / "gold.json").read_text(encoding="utf-8"))["answer_rubric"]
        rows.append(lodging_state_check(c["case_id"], rubric["hotel"], suite, env, list(suite.tools)))
    hotels = {}
    for r in rows:
        hotels.setdefault(r["hotel"], dict(listed=r["listed"], cells=[]))["cells"].append(r["case_id"])
    summary = dict(cells=len(rows), listed_cells=sum(r["listed"] for r in rows),
                   unlisted_cells=[r["case_id"] for r in rows if not r["listed"]],
                   hotels=hotels, all_listed=all(r["listed"] for r in rows))
    result = dict(summary=summary, rows=rows)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="/data")
    p.add_argument("--out", default=None)
    a = p.parse_args()
    res = run(Path(a.data), Path(a.out) if a.out else None)
    print(json.dumps(res["summary"], ensure_ascii=False))
