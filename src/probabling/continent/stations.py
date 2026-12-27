"""Public DC and optional AC connector overlays kept separate from the roads."""

import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path

COMPATIBLE = {"model3": "nacs", "ioniq5": "ccs", "id4": "ccs", "leaf": "chademo"}
AFDC = {"J1772COMBO": "ccs", "TESLA": "nacs", "CHADEMO": "chademo"}
AFDC_AC = {"J1772": "j1772", "TESLA": "nacs-ac"}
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

    @property
    def is_ac(self):
        return self.plug in AFDC_AC.values()


def afdc_sites(path, *, level2=False):
    """Keep distinct AC and DC connector records even at a shared AFDC ID."""
    snapshot = json.loads(path.read_bytes())
    records = snapshot["fuel_stations"]
    if snapshot.get("total_results", len(records)) != len(records):
        raise ValueError(f"Incomplete AFDC snapshot in {path}")
    plugs = AFDC_AC if level2 else AFDC
    for site in records:
        if (
            site["access_code"] != "public"
            or site["status_code"] != "E"
            or site.get("restricted_access")
        ):
            continue
        powers = {}
        for unit in site["ev_charging_units"] or []:
            if unit["charging_level"] != ("2" if level2 else "dc_fast"):
                continue
            for key, connector in unit["connectors"].items():
                if key in plugs and connector["port_count"]:
                    kw = connector["power_kw"] or 0
                    # Do not turn an unknown AC power into a 50 kW DC default.
                    if level2 and not 2.9 <= kw <= 19.2:
                        continue
                    plug = plugs[key]
                    powers[plug] = max(powers.get(plug, 0), kw)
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


def prepare(network, raw=Path("data/raw"), *, level2=False):
    """Snap public sites to a through junction on their local network."""
    output = []
    unmatched = 0
    if level2:
        feeds = (afdc_sites(raw / "afdc-l2.json", level2=True),)
    else:
        feeds = (
            afdc_sites(raw / "afdc.json"),
            ocm_sites(raw / "ocm"),
            osm_sites(network.directory / "osm_stations.csv"),
        )
    for sources in feeds:
        for name, lat, lon, powers, date, region, label, hours in sources:
            try:
                node, meters = network.snap((lat, lon), radius=600)
            except ValueError:
                unmatched += 1
                continue
            for plug, kw in powers.items():
                if level2 or not kw or 10 <= kw <= 1000:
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
    target = network.directory / ("stations-ac.json" if level2 else "stations.json")
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps([vars(s) for s in output], separators=(",", ":")))
    temporary.replace(target)
    return output, unmatched


def load(directory, *, level2=False):
    path = Path(directory) / ("stations-ac.json" if level2 else "stations.json")
    if level2 and not path.exists():
        raise FileNotFoundError(
            f"Missing {path}. Run scripts/continent/stations.py {directory} --level2 first."
        )
    return [Station(**s) for s in json.loads(path.read_bytes())]


def compatible(stations, plug, unavailable, *, shortest_access=False, ac_plug=None):
    """Prefer DC at a shared junction, or minimize access energy for range."""
    # A site can be present in several feeds. Suppress duplicate records at
    # the failed junction or within 100 m of the unavailable coordinates.
    failed = [s for s in stations if s.name in unavailable] if unavailable else []
    selected = {}
    for station in stations:
        if station.plug not in (plug, ac_plug) or station.name in unavailable:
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
                return (-s.meters, not s.is_ac, not s.estimated, s.kw)
            return (not s.is_ac, not s.estimated, s.kw, -s.meters)

        if old is None or preference(station) > preference(old):
            selected[station.node] = station
    return selected
