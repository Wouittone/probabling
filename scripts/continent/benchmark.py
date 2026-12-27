"""Offline geographical, urban, reference and long-haul road/EV workloads."""

import argparse
import csv
import hashlib
import json
import math
import platform
import sqlite3
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from time import perf_counter

import numpy as np

from probabling.charging import CURVES
from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import ENGINE, Network, cost
from probabling.continent.planner import Planner
from probabling.continent.simulate import Simulation
from probabling.continent.stations import AFDC_AC
from probabling.continent.weather import Conditions

BENCH = Path("benchmarks")
BASELINES = ("full", "fixed80", "normal")
METRICS = (
    "km",
    "minutes",
    "drive",
    "p50",
    "p95",
    "pause",
    "kwh",
    "charge",
    "stops",
    "euros",
    "generalized",
    "score",
    "penalty",
    "reach",
    "assumed_limit_km",
)


def model_identity(network, *extra, landmarks=None):
    """Track model sources and the particular mapped graph used in a run."""
    digest = hashlib.sha256()
    root = Path("src/probabling")
    for path in [
        Path(__file__),
        ENGINE,
        *sorted(root.rglob("*.py")),
        root / "continent/coefficients.json",
        *extra,
    ]:
        digest.update(path.read_bytes())
    maps = [
        network.coords,
        network.arcs,
        network.offsets,
        network.reverse,
        network.reverse_offsets,
        network.sizes,
    ]
    paths = [Path(m.filename) for m in maps]
    if landmarks:
        paths.extend(sorted(landmarks.glob("*.bin")))
        paths.append(landmarks / "index.json")
    if network.shortcuts:
        paths.extend(sorted(network.shortcuts.directory.glob("*.npy")))
        paths.append(network.shortcuts.directory / "shortcuts.json")
    return {
        "files": [
            (str(p.resolve()), p.stat().st_size, p.stat().st_mtime_ns) for p in paths
        ],
        "model": digest.hexdigest(),
        "python": platform.python_version(),
        "numpy": np.__version__,
    }


def identity(args, network, names, defaults, stations):
    """Prevent reusing results after an input, model or workload change."""
    return {
        **model_identity(network, landmarks=args.landmarks),
        "request": asdict(defaults),
        "cases": names,
        "curves": args.curves,
        "check_roads": not args.skip_road_check,
        "stations": stations,
    }


class Checkpoint:
    """Commit each EV evaluation and independent road check as one transaction."""

    def __init__(self, database, config, resume, start):
        self.db = database
        self.start = start
        self.previous = 0.0
        self.reused = 0
        key = json.dumps(config, sort_keys=True, allow_nan=False)
        database.execute("PRAGMA journal_mode=WAL")
        database.execute("PRAGMA synchronous=NORMAL")
        with database:
            database.execute("CREATE TABLE IF NOT EXISTS config (identity TEXT)")
            database.execute(
                "CREATE TABLE IF NOT EXISTS results (id TEXT PRIMARY KEY, elapsed REAL, payload TEXT)"
            )
            existing = database.execute("SELECT identity FROM config").fetchone()
            if resume and existing:
                if key != existing[0]:
                    raise ValueError(
                        "Benchmark inputs changed. Use a new output directory or omit --resume."
                    )
                self.previous = database.execute(
                    "SELECT coalesce(max(elapsed),0) FROM results"
                ).fetchone()[0]
            else:
                database.execute("DELETE FROM config")
                database.execute("DELETE FROM results")
                database.execute("INSERT INTO config VALUES (?)", (key,))

    def elapsed(self):
        return self.previous + perf_counter() - self.start

    def _lookup(self, key):
        saved = self.db.execute(
            "SELECT payload FROM results WHERE id=?", (key,)
        ).fetchone()
        if saved:
            self.reused += 1
        return saved

    def _store(self, key, payload):
        with self.db:
            self.db.execute(
                "INSERT INTO results VALUES (?,?,?)",
                (key, self.elapsed(), json.dumps(payload, allow_nan=False)),
            )
        return payload

    def run(self, key, fn, *args):
        saved = self._lookup(key)
        if saved:
            return json.loads(saved[0])
        return self._store(key, fn(*args))

    def parallel(self, jobs, fn, workers):
        """Only the calling thread reads or commits SQLite transactions."""
        results = {}
        pending = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for key, job in jobs.items():
                saved = self._lookup(key)
                if saved:
                    results[job] = json.loads(saved[0])
                else:
                    pending[pool.submit(fn, job)] = (key, job)
            for future in as_completed(pending):
                key, job = pending[future]
                results[job] = self._store(key, future.result())
        return results


def inputs(network, suite, *, holdout=False):
    if holdout and suite not in ("urban", "trips"):
        raise ValueError("Held-out pairs are available for the urban and trips suites")
    if suite == "grid":
        with (network.directory / "pairs.csv").open() as file:
            for r in csv.DictReader(file):
                yield (
                    f"{r['latitude']}/{r['longitude']}",
                    r["kind"],
                    int(r["origin"]),
                    int(r["destination"]),
                )
        return
    directory = BENCH / "holdout" if holdout else BENCH
    with (directory / (suite + ".csv")).open() as file:
        for r in csv.DictReader(file):
            points = [
                (float(r[x + "_lat"]), float(r[x + "_lon"]))
                for x in ("origin", "destination")
            ]
            yield r["id"], r["region"], *points


def road_check(network, start, end, metric):
    weights = []
    result = {}
    for astar in (True, False):
        used = network.shortcuts.queries if network.shortcuts else 0
        tick = perf_counter()
        path = network.route(start, end, metric, astar=astar, bounds=(1, 0))
        label = "dijkstra"
        if astar:
            label = "indexed" if network.shortcuts else "astar"
            if network.shortcuts:
                result["used_shortcut"] = network.shortcuts.queries > used
        result[label + "_ms"] = round((perf_counter() - tick) * 1000, 3)
        result[label + "_settled"] = path.settled
        if math.isfinite(path.weight):
            network.check_path(start, end, path.arcs)
            actual = cost(metric, network.arcs[path.arcs]).sum()
            if not math.isclose(actual, path.weight, abs_tol=1e-8):
                raise ValueError(f"{label} score mismatch on {start} to {end}")
        weights.append(path.weight)
    if not math.isclose(*weights, abs_tol=1e-8, rel_tol=1e-10):
        raise ValueError(
            f"Road query differs from Dijkstra at {start}, {end}: {weights}"
        )
    result["road_check"] = "equal" if math.isfinite(weights[0]) else "disconnected"
    return result


def independent_check(network, ev, req):
    # This tests sampling stability under the fitted model only.
    test = replace(req, seed=req.seed + 17777, deadline=ev["p95"])
    replay = Simulation(network, Driving(test)).run(ev.legs)
    check = {
        "replay_on_time_at_p95": replay["on_time"],
        "replay_score_delta": replay["score"] - ev["score"],
    }
    if req.conditions:
        check.update(
            replay_reach=replay["reach"],
            replay_reach_mc_se=replay["reach_mc_se"],
            replay_passed=replay["reach"] + 1e-12 >= req.reach,
        )
    elif not math.isclose(replay["reach"], ev["reach"], abs_tol=1e-12):
        raise ValueError("Analytic probability changed with random seed")
    return check


def evaluate(planner, src, dst, req, replay=True):
    index = planner.network.shortcuts
    before = index.queries if index else 0
    tick = perf_counter()
    if isinstance(src, tuple):
        try:
            outcome = planner.plan(src, dst, req)
        except ValueError as exc:
            if "No suitable junction" not in str(exc):
                raise
            return {"status": "snap", "ms": (perf_counter() - tick) * 1000}, None
    else:
        outcome = planner.solve(src, dst, req)
    # Include the generation of explanations and warnings in latency.
    # Serialization of road geometry and the offline HTML are separate exports.
    public = outcome.as_dict(planner.network, paths=False)
    row = {
        "status": public["status"],
        "ms": (perf_counter() - tick) * 1000,
        "frontier": len(public["alternatives"]),
        "evaluations": outcome.diagnostics.get("evaluations", 0),
    }
    if index:
        row["shortcut_queries"] = index.queries - before
    if "snap_m" in outcome.diagnostics:
        row["origin_snap_m"], row["destination_snap_m"] = outcome.diagnostics["snap_m"]
    if summary := outcome.diagnostics.get("adaptive_speed"):
        row["original_score"] = summary["original_score"]
        row["speed_evaluations"] = summary["extra_evaluations"]
    if links := outcome.diagnostics.get("station_links"):
        row.update({"links_" + key: value for key, value in links.items()})
    if grid := outcome.diagnostics.get("charge_grid"):
        row.update({"grid_" + key: value for key, value in grid.items()})
    if via := outcome.diagnostics.get("via"):
        row.update({"via_" + key: value for key, value in via.items()})
    if comparison := outcome.diagnostics.get("dc_comparison"):
        row.update({"inventory_" + key: value for key, value in comparison.items()})
        scores = [
            comparison[k]
            for k in ("dc_score", "mixed_score")
            if comparison[k] is not None
        ]
        if bool(scores) != bool(outcome.alternatives) or (
            scores and abs(outcome.alternatives[0]["score"] - min(scores)) > 1e-7
        ):
            raise ValueError(
                "The best plan from one of the station inventories was lost"
            )
    if "range_search" in outcome.diagnostics:
        check = outcome.diagnostics["range_search"]
        row["range_status"] = check["status"]
        row["range_settled"] = check["settled"]
        row["minimum_stops"] = check["minimum_stops"]
    if outcome.baselines:
        fast = outcome.baselines["fastest_road"]
        row.update(
            road_km=fast["km"],
            road_minutes=fast["drive"],
            road_kwh=fast["kwh"],
            direct_status=fast["status"],
        )
        for policy in BASELINES:
            base = outcome.baselines[policy]
            if base and base["status"] == "ok":
                row[policy + "_score"] = base["score"]
                row[policy + "_minutes"] = base["minutes"]
    if outcome.alternatives:
        winner = outcome.alternatives[0]
        row.update({name: winner[name] for name in METRICS})
        if req.conditions:
            uncertainty = (
                "minutes_sd",
                "drive_sd",
                "pause_sd",
                "kwh_sd",
                "euros_sd",
                "generalized_sd",
                "reach_mc_se",
            )
            row.update({name: winner[name] for name in uncertainty})
            if req.reach_margin_se:
                row["reach_after_margin"] = winner["reach_after_margin"]
                if winner["reach_after_margin"] + 1e-12 < req.reach:
                    raise ValueError("Selected route failed the sampling margin")
            if not math.isclose(
                winner["minutes_sd"] ** 2,
                winner["drive_sd"] ** 2
                + winner["pause_sd"] ** 2
                + 2 * winner["drive_pause_cov_min2"],
                abs_tol=1e-9,
            ):
                raise ValueError("The duration variance does not reconcile")
        if req.adaptive_speed:
            row["adaptive_legs"] = sum(leg.mode == "adaptive" for leg in winner.legs)
            original = row.get("original_score")
            if original is not None and winner["score"] > original + 1e-7:
                raise ValueError("A retained speed plan was lost during ranking")
        if req.ac_kw is not None:
            ac = [
                step["station"]
                for step in winner["legs"][1:]
                if step["station"]["connector"] == req.ac_connector
            ]
            row.update(
                ac_stops=len(ac),
                ac_minutes=sum(s["minutes"] for s in ac),
                ac_input_kwh=sum(s["input_kwh"] for s in ac),
            )
        for name in ("ascent_m", "descent_m"):
            row[name] = sum(step[name] for step in winner["legs"])
        if any(
            row.get(p + "_score", math.inf) + 1e-7 < winner["score"] for p in BASELINES
        ):
            raise ValueError("Feasible baseline was lost during ranking")
        if any(
            x["status"] != "ok"
            or x["reach"] + 1e-12 < req.reach
            or (req.max_stops is not None and x["stops"] > req.max_stops)
            or not math.isclose(x["drive"] + x["pause"], x["minutes"])
            or not math.isclose(x["euros"] + req.vot * x["minutes"], x["generalized"])
            for x in outcome.alternatives
        ):
            raise ValueError("Invalid recommendation")
        if replay:
            row.update(independent_check(planner.network, winner, outcome.request))
    return row, (outcome.origin, outcome.destination)


def percentiles(values):
    if not values:
        return None
    return np.percentile(values, [50, 95, 100]).round(3).tolist()


def summarize(rows, road_rows):
    wins = [r for r in rows if r["status"] == "ok"]
    report = {
        "requests": len(rows),
        "statuses": dict(Counter(r["status"] for r in rows)),
        "range_search": dict(
            Counter(r["range_status"] for r in rows if "range_status" in r)
        ),
        "ms_p50_p95_max_including_failures": percentiles([r["ms"] for r in rows]),
        "with_charging": sum(r["stops"] > 0 for r in wins),
        "max_stops": max((r["stops"] for r in wins), default=None),
        "recovered_beyond_direct_range": sum(
            r["direct_status"] == "range" for r in wins
        ),
        "stopped_for_range": sum(
            r["direct_status"] == "range" and r["stops"] > 0 for r in wins
        ),
        "comparisons": {},
    }
    if road_rows:
        report["road_checks"] = dict(Counter(r["road_check"] for r in road_rows))
        method = "indexed" if "indexed_ms" in road_rows[0] else "astar"
        report[method + "_ms_p50_p95_max"] = percentiles(
            [r[method + "_ms"] for r in road_rows]
        )
        report["dijkstra_ms_p50_p95_max"] = percentiles(
            [r["dijkstra_ms"] for r in road_rows]
        )
    for name in BASELINES:
        # Count gains only where the fastest road needs charging. On easy
        # cases all policies can just drive directly and tie.
        improvements = [
            r[name + "_score"] - r["score"]
            for r in wins
            if r["direct_status"] == "range" and name + "_score" in r
        ]
        report["comparisons"][name] = {
            "jointly_feasible_beyond_direct_range": len(improvements),
            "lower_by_over_one_cent": sum(d > 0.01 for d in improvements),
            "median_eur_saved": round(float(np.median(improvements)), 3)
            if improvements
            else None,
        }
    replay = [r for r in wins if "replay_on_time_at_p95" in r]
    if replay:
        report["mean_replay_on_time_at_p95"] = round(
            float(np.mean([r["replay_on_time_at_p95"] for r in replay])), 6
        )
        report["replay_score_abs_delta_p50_p95_max"] = percentiles(
            [abs(r["replay_score_delta"]) for r in replay]
        )
    checked = [r for r in replay if "replay_passed" in r]
    if checked:
        report["weather"] = {
            "independent_replays": len(checked),
            "below_requested_reach_on_replay": sum(
                not r["replay_passed"] for r in checked
            ),
            "lowest_replay_reach": min(r["replay_reach"] for r in checked),
            "mean_replay_reach": float(np.mean([r["replay_reach"] for r in checked])),
            "kwh_sd_p50_p95_max": percentiles([r["kwh_sd"] for r in checked]),
            "minutes_sd_p50_p95_max": percentiles([r["minutes_sd"] for r in checked]),
        }
    return report


def run(args):
    before = perf_counter()
    network = Network(args.graph, landmarks=args.landmarks, shortcuts=args.shortcuts)
    planner = Planner(network)
    loaded = perf_counter() - before
    dest = args.output or (args.graph / "holdout" if args.holdout else args.graph)
    dest.mkdir(exist_ok=True, parents=True)
    names = list(inputs(network, args.suite, holdout=args.holdout))
    if args.ids:
        names = [entry for entry in names if entry[0] in args.ids]
        if len(names) != len(args.ids):
            raise ValueError("Unknown or duplicate benchmark ID")
    prefix = dest / args.suite
    rows, roads = [], []

    def request(curve):
        return Trip(
            curve=curve,
            battery=CURVES[curve].usable_kwh * args.soc,
            samples=args.samples,
            departure_hour=args.hour,
            power_factor=args.power_factor,
            consumption_factor=args.consumption_factor,
            hvac_kw=args.hvac_kw,
            ac_kw=args.ac_kw,
            ac_plug=args.ac_plug,
            eco_kmh=args.eco_kmh,
            adaptive_speed=args.adaptive_speed,
            station_links=args.station_links,
            charge_step=args.charge_step,
            via_minutes=args.via_minutes,
            energy_sigma=args.energy_sigma,
            conditions=Conditions() if args.weather else None,
            reach_margin_se=args.reach_margin_se,
            use_terrain=not args.flat,
            max_stops=args.max_stops,
            mode=args.risk,
            vot=args.vot,
        )

    defaults = request(args.curves[0])
    if defaults.ac_kw is not None:
        planner.station_records(defaults)
        loaded = perf_counter() - before
    metric = Driving(defaults).time
    stations = hashlib.sha256(
        (network.directory / "stations.json").read_bytes()
    ).hexdigest()
    settings = identity(args, network, names, defaults, stations)
    if defaults.ac_kw is not None:
        settings["stations_ac_sha256"] = hashlib.sha256(
            (network.directory / "stations-ac.json").read_bytes()
        ).hexdigest()
    if len(set(args.curves)) != len(args.curves):
        raise ValueError("Duplicate benchmark profile")
    print(
        f"{len(names)} pairs × {len(args.curves)} profiles, loaded in {loaded:.3f}s",
        flush=True,
    )
    with (
        closing(sqlite3.connect(prefix.with_suffix(".sqlite"))) as db,
        prefix.with_suffix(".jsonl").open("a+") as log,
    ):
        checkpoint = Checkpoint(db, settings, args.resume, before)
        log.seek(0)
        log.truncate()
        for index, (key, region, src, dst) in enumerate(names):
            pair = None
            for curve in args.curves:
                req = request(curve)
                ev, pair = checkpoint.run(
                    f"{key}/{curve}", evaluate, planner, src, dst, req
                )
                row = {"id": key, "region": region, "curve": curve, **ev}
                rows.append(row)
                print(json.dumps(row, allow_nan=False), file=log, flush=True)
                if args.suite != "grid":
                    print(
                        key,
                        curve,
                        row["status"],
                        round(row["ms"]),
                        row.get("stops"),
                        flush=True,
                    )
            if pair and not args.skip_road_check:
                reference = checkpoint.run(
                    f"{key}/roads", road_check, network, *pair, metric
                )
                roads.append({"id": key, **reference})
            if index % 25 == 0:
                print(
                    index + 1, len(names), round(perf_counter() - before, 1), flush=True
                )
    for path, records in [
        (prefix.with_suffix(".csv"), rows),
        (dest / (args.suite + "-roads.csv"), roads),
    ]:
        if not records:
            continue
        with path.open("w") as file:
            fields = list(dict.fromkeys(k for r in records for k in r))
            writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for row in records:
                writer.writerow(
                    {
                        k: round(v, 6) if isinstance(v, float) else v
                        for k, v in row.items()
                    }
                )
    report = {
        "suite": args.suite,
        "holdout": args.holdout,
        "pairs": len(names),
        "curves": args.curves,
        "samples": args.samples,
        "seed": defaults.seed,
        "departure_hour": args.hour,
        "initial_soc": args.soc,
        "ac_kw": args.ac_kw,
        "ac_plug": args.ac_plug,
        "eco_kmh": args.eco_kmh,
        "adaptive_speed": args.adaptive_speed,
        "station_links": args.station_links,
        "charge_step": args.charge_step,
        "via_minutes": args.via_minutes,
        "stations_ac_sha256": settings.get("stations_ac_sha256"),
        "power_factor": args.power_factor,
        "consumption_factor": args.consumption_factor,
        "hvac_kw": args.hvac_kw,
        "energy_sigma": args.energy_sigma,
        "stop_limit": args.max_stops,
        "risk": args.risk,
        "vot": args.vot,
        "uses_terrain": defaults.use_terrain and network.terrain,
        "landmark_nodes": network.landmarks.nodes if network.landmarks else [],
        "graph": network.stats,
        "stations_sha256": stations,
        "python": platform.python_version(),
        "numpy": np.__version__,
        "machine": platform.machine(),
        "latency_scope": "loaded graph to ranked alternatives and explanations, excluding geometry and file exports",
        "load_seconds": round(loaded, 3),
        "wall_seconds": round(checkpoint.elapsed(), 3),
        "reused_measurements": checkpoint.reused,
        "first_request_ms": round(rows[0]["ms"], 3),
        **summarize(rows, roads),
        "profiles": {
            c: summarize([r for r in rows if r["curve"] == c], []) for c in args.curves
        },
    }
    if defaults.conditions:
        report["conditions"] = asdict(defaults.conditions)
        report["reach_margin_se"] = defaults.reach_margin_se
    if network.shortcuts:
        info = network.shortcuts.info
        report["shortcuts"] = {
            k: info[k] for k in ("degree", "vertices", "heads", "tables")
        }
        report["shortcuts"]["planner_queries"] = sum(
            r.get("shortcut_queries", 0) for r in rows
        )
        report["shortcuts"]["road_checks"] = sum(r["used_shortcut"] for r in roads)
    if args.suite == "trips" and not args.holdout:
        with (BENCH / "osrm.csv").open() as file:
            reference = {r["id"]: r for r in csv.DictReader(file)}
        common = [r for r in rows if r["curve"] == args.curves[0] and "road_km" in r]
        report["osrm_pairs"] = len(common)
        for key, source, factor in [
            ("road_km", "distance_m", 1000),
            ("road_minutes", "duration_s", 60),
        ]:
            delta = [
                100 * (r[key] * factor / float(reference[r["id"]][source]) - 1)
                for r in common
            ]
            report[key + "_absolute_pct_p50_p95_max"] = percentiles(
                list(map(abs, delta))
            )
            report[key + "_median_signed_pct"] = (
                round(float(np.median(delta)), 3) if delta else None
            )
    prefix.with_suffix(".json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    del report["profiles"]
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "suite",
        choices=[
            "grid",
            "trips",
            "urban",
            "long",
            "intercity",
            "multileg",
            "via",
            "taper",
        ],
    )
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--landmarks", type=Path)
    p.add_argument("--shortcuts", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--curves", nargs="+", choices=CURVES, default=list(CURVES))
    p.add_argument("--ids", nargs="+")
    p.add_argument(
        "--holdout",
        action="store_true",
        help="use the separate frozen urban or trips pairs",
    )
    p.add_argument("--hour", type=float, default=12)
    p.add_argument(
        "--soc",
        type=float,
        default=0.8,
        help="initial state of charge as a fraction of each preset's usable energy",
    )
    p.add_argument("--samples", type=int, default=4096)
    p.add_argument(
        "--reach-margin-se", type=float, default=0.0, help="numeric reach margin in SE"
    )
    p.add_argument(
        "--weather",
        action="store_true",
        help="use the CLI weather and power distributions",
    )
    p.add_argument("--power-factor", type=float, default=1.0)
    p.add_argument("--ac-kw", type=float)
    p.add_argument("--ac-plug", choices=sorted(AFDC_AC.values()))
    p.add_argument("--eco-kmh", type=float)
    p.add_argument("--adaptive-speed", action="store_true")
    p.add_argument("--station-links", action="store_true")
    p.add_argument("--charge-step", type=int)
    p.add_argument("--via-minutes", type=float)
    p.add_argument("--flat", action="store_true")
    p.add_argument("--consumption-factor", type=float, default=Trip.consumption_factor)
    p.add_argument("--hvac-kw", type=float, default=Trip.hvac_kw)
    p.add_argument("--energy-sigma", type=float, default=Trip.energy_sigma)
    p.add_argument("--max-stops", type=int)
    p.add_argument("--risk", choices=["neutral", "averse"], default="neutral")
    p.add_argument("--vot", type=float, default=Trip.vot)
    p.add_argument("--skip-road-check", action="store_true")
    p.add_argument(
        "--resume",
        action="store_true",
        help="reuse completed evaluations in the output directory after verifying the inputs",
    )
    sys.exit(run(p.parse_args()))
