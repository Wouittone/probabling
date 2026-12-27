"""Public DC connector overlays kept separate from the OSM database."""

import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path

COMPATIBLE = {"model3": "nacs", "ioniq5": "ccs", "id4": "ccs", "leaf": "chademo"}
AFDC = {"J1772COMBO": "ccs", "TESLA": "nacs", "CHADEMO": "chademo"}
OCM = {32: "ccs", 27: "nacs", 2: "chademo"}


@dataclass(frozen=True)
class Station:
    name: str
    node: int
    kw: float
    meters: float
    lat: float
    lon: float
    plug: str
    verified: str
    region: str
    estimated: bool = False
    label: str = ""
    hours: str = ""


def afdc_sites(path):
    for site in json.loads(path.read_bytes())["fuel_stations"]:
        if (
            site["access_code"] != "public"
            or site["status_code"] != "E"
            or site.get("restricted_access")
        ):
            continue
        powers = {}
        for unit in site["ev_charging_units"] or []:
            if unit["charging_level"] != "dc_fast":
                continue
            for key, connector in unit["connectors"].items():
                if key in AFDC and connector["port_count"]:
                    plug = AFDC[key]
                    powers[plug] = max(powers.get(plug, 0), connector["power_kw"] or 0)
        if powers:
            yield (
                f"afdc-{site['id']}",
                site["latitude"],
                site["longitude"],
                powers,
                site.get("date_last_confirmed") or "",
                site["country"],
                ", ".join(
                    filter(
                        None,
                        [site.get("station_name"), site.get("city"), site.get("state")],
                    )
                ),
                site.get("access_days_time") or "",
            )


def ocm_sites(folder):
    for path in sorted(folder.glob("*/*.json")):
        if path.parent.name in {"US", "CA", "PR"}:
            continue
        site = json.loads(path.read_bytes())
        if (
            site["DataProviderID"] != 1
            or site.get("UsageTypeID") not in {1, 4, 5}
            or site.get("StatusTypeID") != 50
        ):
            continue
        powers = {}
        for unit in site.get("Connections", []):
            plug = OCM.get(unit["ConnectionTypeID"])
            if not plug or unit.get("StatusTypeID", 50) != 50:
                continue
            if unit.get("LevelID") != 3 and unit.get("CurrentTypeID") != 30:
                continue
            powers[plug] = max(powers.get(plug, 0), unit.get("PowerKW") or 0)
        if powers:
            loc = site["AddressInfo"]
            yield (
                f"ocm-{site['ID']}",
                loc["Latitude"],
                loc["Longitude"],
                powers,
                (site.get("DateLastVerified") or "")[:10],
                path.parent.name,
                ", ".join(filter(None, [loc.get("Title"), loc.get("Town")])),
                "",
            )


def osm_sites(path):
    with path.open() as file:
        for record in csv.DictReader(file):
            power = {
                key: float(record[key])
                for key in OCM.values()
                if float(record[key]) > 0
            }
            if power:
                yield (
                    "osm-" + record["id"],
                    float(record["lat"]),
                    float(record["lon"]),
                    power,
                    "",
                    "OSM",
                    "",
                    "",
                )


def prepare(network, raw=Path("data/raw")):
    """Snap public sites to a through junction on their local network."""
    output = []
    unmatched = 0
    for sources in (
        afdc_sites(raw / "afdc.json"),
        ocm_sites(raw / "ocm"),
        osm_sites(network.directory / "osm_stations.csv"),
    ):
        for name, lat, lon, powers, date, region, label, hours in sources:
            try:
                node, meters = network.snap((lat, lon), radius=600)
            except ValueError:
                unmatched += 1
                continue
            for plug, kw in powers.items():
                if not kw or 10 <= kw <= 1000:
                    output.append(
                        Station(
                            name,
                            node,
                            kw or 50,
                            round(meters, 1),
                            lat,
                            lon,
                            plug,
                            date,
                            region,
                            not kw,
                            label,
                            hours,
                        )
                    )
    target = network.directory / "stations.json"
    target.write_text(json.dumps([vars(s) for s in output], separators=(",", ":")))
    return output, unmatched


def load(directory):
    return [
        Station(**s)
        for s in json.loads((Path(directory) / "stations.json").read_bytes())
    ]


def compatible(stations, plug, unavailable, *, shortest_access=False):
    """Prefer known high power, or minimize driveway energy for a range test."""
    # A site can be present in several feeds. Suppress duplicate records at
    # the failed junction or within 100 m of the unavailable coordinates.
    failed = [s for s in stations if s.name in unavailable] if unavailable else []
    selected = {}
    for station in stations:
        if station.plug != plug or station.name in unavailable:
            continue
        if failed and any(
            station.node == s.node
            or 111_200
            * math.hypot(
                station.lat - s.lat,
                (station.lon - s.lon) * math.cos(math.radians(s.lat)),
            )
            <= 100
            for s in failed
        ):
            continue
        old = selected.get(station.node)

        def preference(s):
            if shortest_access:
                return (-s.meters, not s.estimated, s.kw)
            return (not s.estimated, s.kw, -s.meters)

        if old is None or preference(station) > preference(old):
            selected[station.node] = station
    return selected
