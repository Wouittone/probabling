"""Pair continental road tests at 80% and 20% initial state of charge."""

import json
from decimal import Decimal
from pathlib import Path

from speed_trials import index, records


def compare(rows):
    direct = [(a, b) for _, a, b in rows if a["status"] == b["status"] == "ok"]

    def scores(replay):
        def price(row):
            return Decimal(row["score"]) + (
                Decimal(row["replay_score_delta"]) if replay else 0
            )

        delta = [price(b) - price(a) for a, b in direct]
        cent = Decimal("0.01")
        return {
            "lower": sum(d < -cent for d in delta),
            "higher": sum(d > cent for d in delta),
            "tied": sum(abs(d) <= cent for d in delta),
        }

    visits = [int(b["ac_stops"] or 0) for _, _, b in rows]
    return {
        "requests": len(rows),
        "standard_ok": sum(s["status"] == "ok" for s, _, _ in rows),
        "dc_ok": sum(a["status"] == "ok" for _, a, _ in rows),
        "mixed_ok": sum(b["status"] == "ok" for _, _, b in rows),
        "newly_feasible": sum(
            a["status"] != "ok" and b["status"] == "ok" for _, a, b in rows
        ),
        "trips_using_ac": sum(n > 0 for n in visits),
        "ac_visits": sum(visits),
        "common": len(direct),
        "original": scores(False),
        "replay": scores(True),
    }


def report(root):
    standard, dc, mixed = [
        index(records(root / folder / "grid.csv"))
        for folder in ("", "depleted/dc", "depleted/ac")
    ]
    if not standard.keys() == dc.keys() == mixed.keys():
        raise ValueError("Mismatched grid requests")
    rows = []
    for key, s in standard.items():
        a, b = dc[key], mixed[key]
        if a["status"] == "ok" and (s["status"] != "ok" or b["status"] != "ok"):
            raise ValueError(f"Lost feasibility at {key}")
        if b.get("inventory_dc_score") and a["score"] != b["inventory_dc_score"]:
            raise ValueError(f"DC control changed at {key}")
        rows.append((s, a, b))
    return {
        "all": compare(rows),
        "profiles": {
            name: compare([r for r in rows if r[0]["curve"] == name])
            for name in sorted({s["curve"] for s in standard.values()})
        },
    }


if __name__ == "__main__":
    print(json.dumps(report(Path("benchmarks/north-america")), indent=2))
