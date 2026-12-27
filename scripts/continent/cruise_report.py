"""Build the standalone cruise comparison and a spreadsheet of station decisions."""

import csv
import gzip
import io
import json
from pathlib import Path


def load(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def decision_rows(tag, case):
    def name(key):
        if key in ("start", "end"):
            return case["from" if key == "start" else "to"]
        return case["sites"][key]["name"]

    for mph, speed in case["speeds"].items():
        for i, decision in enumerate(speed["decisions"], 1):
            for option in decision["options"]:
                site = case["sites"].get(option["id"], {})
                row = {
                    "case": tag,
                    "ceiling_mph": int(mph),
                    "leg": i,
                    "from_id": decision["from"],
                    "from_name": name(decision["from"]),
                    "planned_departure_pct": decision["target_pct"],
                    "to_id": option["id"],
                    "to_name": name(option["id"]),
                    "street": site.get("street"),
                    "city": site.get("city"),
                    "station_kw": site.get("kw"),
                    "confirmed": site.get("verified"),
                    "selected": option["chosen"],
                    "reason": option["reason"],
                    "replay_status": option.get("replay_status"),
                    "conditional_reach": option.get("reach"),
                    "prefix_reach": option.get("cumulative_reach"),
                    "departure_floor_sd": option.get("margin_sd"),
                    "standalone_required_sd": (
                        (option["required_kwh"] - option["kwh"]) / option["kwh_sd"]
                        if option.get("kwh_sd")
                        else None
                    ),
                    "standalone_required_pct": option.get("required_pct"),
                    "standalone_required_kwh": option.get("required_kwh"),
                    "standalone_full_reach": option.get("full_reach"),
                    "alternative_departure_pct": option.get("departure_pct"),
                    "alternative_stops": " / ".join(option.get("itinerary", ())),
                    "alternative_trip_reach": option.get("plan_reach"),
                    "alternative_trip_min": option.get("minutes"),
                    "alternative_trip_min_sd": option.get("minutes_sd"),
                    "alternative_trip_eur": option.get("euros"),
                    "alternative_generalized_eur": option.get("score"),
                }
                for k in (
                    "km",
                    "kwh",
                    "kwh_sd",
                    "reach_mc_se",
                    "direct_finish_full",
                    "charge_to_pct",
                    "probability_of_charging",
                    "stop_minutes",
                    "stop_minutes_sd",
                    "search_reach",
                    "search_score",
                ):
                    row[k] = option.get(k)
                yield row


def spreadsheet(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        # Guard external station names and addresses in spreadsheet applications.
        writer.writerow(
            {
                k: "'" + v
                if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                else v
                for k, v in row.items()
            }
        )
    return stream.getvalue()


def california(root):
    current = load(root / "weather.json")
    original = load(root / "journey.json")
    online = load(root / "online.json")
    paths = load(root / "paths.json.gz")
    sites = {}
    locations = (
        ("Rivian Adventure Network", "46365 West Panoche Rd", "Firebaugh"),
        ("Countryside Market / Shell", "9741 South Enos Ln", "Bakersfield"),
    )
    for leg, (name, street, city) in zip(
        current["scenarios"]["dashboard"]["legs"][1:], locations, strict=True
    ):
        s = leg["station"]
        lat, lon = s["coordinates"]
        sites[s["id"]] = {
            "name": name,
            "street": street,
            "city": city,
            "kw": s["kw"],
            "verified": s["verified"],
            "lat": lat,
            "lon": lon,
        }
    return {
        **current,
        "from": "San Francisco",
        "to": "Los Angeles",
        "start": original["start"],
        "end": original["end"],
        "sites": sites,
        "map": {k: paths[k] for k in ("land", "states", "lakes")},
        "paths": paths["via"],
        "online": online,
    }


def render(root, output):
    if output.suffix.lower() == ".csv":
        raise ValueError("Choose an HTML output path. A CSV is saved beside it.")
    folder = root / "cruise"
    geometry = load(folder / "paths.json.gz")
    online = load(folder / "online.json")
    sweep = load(folder / "sweep.json.gz")
    data = {}
    rows = []
    for tag in ("az", "ok"):
        case = load(folder / (tag + ".json"))
        rows.extend(decision_rows(tag, case))
        data[tag] = {
            **case,
            **geometry[tag],
            "references": online[tag],
            "sweep": sweep[tag],
            "sensitivity": load(folder / (tag + "-sensitivity.json")),
        }
    data["ca"] = california(root / "sf-la")
    data["field"] = load(root / "weather/field.json")
    data["csv"] = spreadsheet(rows)
    template = Path(__file__).with_name("cruise.html").read_text(encoding="utf-8")
    payload = json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(
        template.replace("__CRUISE__", payload.replace("<", "\\u003c")),
        encoding="utf-8",
    )
    csv_path = output.with_suffix(".csv")
    csv_path.write_text(data["csv"], encoding="utf-8")
    print("Station decisions", csv_path.resolve().as_uri())
