"""Combine additive road searches, nonlinear charging and stochastic scoring."""

import math
from collections import Counter
from dataclasses import asdict, dataclass, field

import numpy as np

from .charge_grid import joint_targets
from .clock import localize
from .connections import one_stop, reconnect
from .driving import MODES, Driving, Trip
from .feasibility import find_witness, weather_retries, witness_plans
from .graph import ASSUMED, TOLL
from .links import StationLinks
from .pace import refine_speeds, speed_effect
from .refine import adjacent_targets, refine_targets
from .search import Corridor, Leg
from .simulate import Evaluation, Simulation
from .stations import compatible, load


def _admissible(ev):
    return ev["status"] == "ok"


def _best_score(cache):
    return min((ev["score"] for ev in cache.values() if _admissible(ev)), default=None)


def frontier(evaluations, *, for_display=False):
    """Choose the best feasible score and representative nondominated extremes."""
    active = ("minutes", "euros", "penalty")
    distinct = {}
    for item in evaluations:
        if item["status"] == "ok":
            key = tuple(item[k] for k in active)
            distinct.setdefault(key, item)
    pool = [
        item
        for key, item in distinct.items()
        if not any(
            other != key and all(a <= b for a, b in zip(other, key, strict=True))
            for other in distinct
        )
    ]
    if not pool:
        return []
    pool.sort(key=lambda v: (v["score"], v["minutes"], v["euros"], v["stops"]))
    extremes = [min(pool, key=lambda v: v[key]) for key in active]
    chosen = []
    for item in [pool[0], *extremes, *pool]:
        if any(item is old for old in chosen):
            continue
        # Preserve the exact best plan and all proposals for refinement.
        # Skip alternatives whose displayed differences would all be zero.
        if for_display and any(
            abs(item["minutes"] - old["minutes"]) < 0.05
            and abs(item["euros"] - old["euros"]) < 0.005
            and abs(item["penalty"] - old["penalty"]) < 0.005
            and item["stops"] == old["stops"]
            for old in chosen
        ):
            continue
        chosen.append(item)
        if len(chosen) == 3:
            break
    return chosen


def explain(item, winner):
    time = item["minutes"] - winner["minutes"]
    money = item["euros"] - winner["euros"]
    duration = (
        f"{abs(time):.1f} min {'slower' if time >= 0 else 'faster'}"
        if abs(time) >= 0.05
        else "Almost the same time"
    )
    price = (
        f"€{abs(money):.2f} {'more' if money >= 0 else 'less'}"
        if abs(money) >= 0.005
        else "nearly the same cash cost"
    )
    text = f"{duration} and {price}."
    if item["stops"] != winner["stops"]:
        delta = item["stops"] - winner["stops"]
        text += f" {abs(delta)} {'more' if delta > 0 else 'fewer'} planned stop{'s' if abs(delta) != 1 else ''}."
    if time * money < 0:
        side = "below" if time > 0 else "above"
        ratio = -money / time
        rate = f"{ratio:.2f}" if ratio >= 0.01 else f"{ratio:.2g}"
        text += f" At neutral risk, this option beats A {side} €{rate}/min."
    if item["penalty"] or winner["penalty"]:
        text += (
            f" The risk penalty changes by €{item['penalty'] - winner['penalty']:+.2f}."
        )
    return text


def _refinement_candidates(evaluations, req):
    """Keep promising capped sequences even before charge targets improve."""
    feasible = [ev for ev in evaluations if ev["status"] == "ok"]
    choices = frontier(feasible)
    if not choices and req.mode == "deadline":
        choices = sorted(
            (ev for ev in evaluations if ev["status"] == "late"),
            key=lambda ev: (-ev["on_time"], ev["minutes"]),
        )[:3]
    leaders = choices[:1]
    if req.max_stops and feasible:
        # A two-stop route with good initial targets can dominate a three-
        # stop route whose provisional targets need refinement. Compare
        # each represented count before eliminating that station sequence.
        by_count = {}
        for option in sorted(feasible, key=lambda ev: ev["score"]):
            if option["stops"] >= 2:
                by_count.setdefault(option["stops"], option)
        leaders = list(by_count.values())
        for option in leaders:
            if all(option is not old for old in choices):
                choices.append(option)
    return choices, leaders


@dataclass
class Outcome:
    request: Trip
    origin: int
    destination: int
    alternatives: list[Evaluation] = field(default_factory=list)
    baselines: dict[str, Evaluation | None] = field(default_factory=dict)
    diagnostics: dict = field(default_factory=dict)
    status: str = "search_exhausted"

    def as_dict(self, network, *, paths=True):
        """Export snapped road geometry, tagged speed ceilings and stop inventory."""
        data = {
            "status": self.status,
            "request": asdict(self.request),
            "connector": self.request.connector,
            "ac_connector": self.request.ac_connector,
            "origin": self.origin,
            "destination": self.destination,
            "diagnostics": self.diagnostics,
            "alternatives": [],
            "baselines": {
                name: (result.data.copy() if result else None)
                for name, result in self.baselines.items()
            },
            "evidence": {
                "local_traffic_samples": self.alternatives[0]["traffic_evidence"][
                    "observations"
                ]
                if self.alternatives
                else 0,
                "traffic_prior": "California PeMS D7 weekdays, May 2012",
                "limit_calibration": network.calibrated,
                "uses_terrain": self.request.use_terrain
                and getattr(network, "terrain", False),
                "warnings": [
                    "The historical delay prior is stale. Check each option for recent local coverage.",
                    "Availability, queues and prices are unverified. Reachability covers energy only.",
                    "Assumed limits are simulation inputs. Turn and access restrictions are incomplete.",
                    "Time and cost are conditional on completing the journey. Research use only.",
                ],
            },
            "attribution": "Roads © OpenStreetMap contributors (ODbL) https://www.openstreetmap.org/copyright. Stations from AFDC, Open Charge Map (CC BY 4.0) and OpenStreetMap.",
        }
        driving = Driving(self.request) if paths else None
        for index, result in enumerate(self.alternatives):
            out = result.data.copy()
            info = result["traffic_evidence"]
            flags = []
            if not info["observations"]:
                flags.append("cold_start")
            if info["stale_km"]:
                flags.append("stale_local_data")
            if info["coverage"] < 0.8:
                flags.append("low_coverage")
            if result["assumed_limit_km"]:
                flags.append("inferred_speed")
            out["warnings"] = flags
            if index:
                out["trade_off"] = explain(result, self.alternatives[0])
            if paths:
                out["legs"] = []
                for leg, step in zip(result.legs, result["legs"], strict=True):
                    if leg.mode == "range":
                        driving.range_metric()
                    source = leg.station.node if leg.station else self.origin
                    ids = network.vertices(source, leg.arcs)
                    coords = network.coords[ids].astype(float) / 1e7
                    edges = network.arcs[leg.arcs]
                    speed = leg.select(
                        lambda m, edges=edges: driving.speed[m][
                            edges["road"], edges["speed"], edges["flags"]
                        ]
                    )
                    known = (edges["flags"] & ASSUMED) == 0
                    out["legs"].append(
                        {
                            **step,
                            "junctions_lat_lon": coords.tolist(),
                            "arc_ids": leg.arcs.tolist(),
                            "osm_ways": edges["way"].tolist(),
                            "modeled_kmh": speed.round(2).tolist(),
                            "speed_effect": speed_effect(leg, driving, edges, speed),
                            "posted_kmh": [
                                int(v) if ok else None
                                for v, ok in zip(edges["speed"], known, strict=True)
                            ],
                        }
                    )
            data["alternatives"].append(out)
        return data


@dataclass
class _DCPaths:
    """Unpruned detours and one-stop finalists shared in one solve only."""

    detours: dict = field(default_factory=dict)
    finalists: list | None = None


class Planner:
    """Reusable road workspace and station index. One request at a time."""

    def __init__(self, network, stations=None, observations=None):
        self.observations = observations
        self.network = network
        self.stations = load(network.directory) if stations is None else stations
        # Explicit fixtures supply their own complete station set. The optional
        # AFDC file is large enough to keep it out of ordinary DC requests.
        self._mixed = stations
        self.by_plug = {}
        self._shareable = {}

    def station_records(self, req):
        if req.ac_connector is None:
            return self.stations
        if self._mixed is None:
            self._mixed = self.stations + load(self.network.directory, level2=True)
        return self._mixed

    def _sites(self, req, *, shortest_access=False, dc_only=False):
        # Keep the complete list for outage matching. A failed AC connector
        # can be another record for a DC charger at the same location.
        ac_plug = None if dc_only else req.ac_connector
        key = (req.connector, ac_plug, shortest_access)
        if not req.unavailable and key in self.by_plug:
            return self.by_plug[key]
        selected = compatible(
            self.station_records(req),
            req.connector,
            req.unavailable,
            ac_plug=ac_plug,
            shortest_access=shortest_access,
        )
        if not req.unavailable:
            self.by_plug[key] = selected
        return selected

    def _dc_paths(self, req, sites):
        if req.ac_kw is None or req.max_stops == 0 or req.unavailable:
            return None
        key = (req.connector, req.ac_connector)
        if key not in self._shareable:
            dc = self._sites(req, dc_only=True)
            index = getattr(self.network, "shortcuts", None)
            # Filtering must preserve tie order. A partially indexed
            # inventory can switch routing engines, changing equal-cost paths.
            self._shareable[key] = (
                0 < len(dc) < len(sites)
                and [node for node, s in sites.items() if not s.is_ac] == list(dc)
                and (index is None or index.covers(sites))
            )
        return _DCPaths() if self._shareable[key] else None

    def plan(self, start, end, req):
        origin, first = self.network.snap(start)
        destination, last = self.network.snap(end)
        result = self.solve(origin, destination, req)
        result.diagnostics["snap_m"] = [first, last]
        return result

    def solve(self, origin, destination, req, *, diversion=None):
        n = self.network
        req = localize(req, n.coords[origin])
        outcome = Outcome(req, origin, destination)
        driving = Driving(req, diversion=diversion)
        sim = Simulation(n, driving, self.observations)
        sites = self._sites(req)
        approaches = None
        if diversion:
            approaches = diversion.approaches(n, origin, sites, driving)
            outcome.diagnostics["nearby_replacements"] = len(approaches)
            if not approaches:
                return outcome
        metrics = driving.metrics()
        paths = {}
        settled = {}
        for name, weights in list(metrics.items()):
            result = n.route(
                origin, destination, weights, bounds=driving.lower_weights(name)
            )
            settled[name] = result.settled
            if not math.isfinite(result.weight):
                outcome.status = "disconnected"
                return outcome
            n.check_path(origin, destination, result.arcs)
            paths[name] = result.arcs
        if self.observations:
            outcome.diagnostics["as_of"] = self.observations.as_of.isoformat()
            penalties = self.observations.penalties(n, driving)
            if penalties:
                congested = n.route(
                    origin,
                    destination,
                    driving.time,
                    penalties=penalties,
                    bounds=(1, 0),
                )
                paths["local_traffic"] = congested.arcs
                settled["local_traffic"] = congested.settled
        if req.toll_per_km and np.any(n.arcs[paths["time"]]["flags"] & TOLL):
            avoid = n.route(
                origin, destination, driving.time + 100 * driving.tolls, bounds=(1, 0)
            )
            settled["avoid_tolls"] = avoid.settled
            paths["avoid_tolls"] = avoid.arcs

        shared = None if diversion else self._dc_paths(req, sites)
        cache, counts, witness = self._candidates(
            outcome, sim, paths, sites, approaches, shared=shared
        )
        # AC stops widen the feasible set but can displace an earlier DC
        # proposal during pruning. Keep both inventories' candidates before
        # validating deadlines, with one correction for the combined set.
        if (
            req.ac_kw is not None
            and req.max_stops != 0
            and (not witness or witness.status == "ok")
            and (counts or (witness and witness.stations))
        ):
            dc = self._sites(req, dc_only=True)
            if dc and (len(dc) < len(sites) or witness):
                previous = len(cache)
                mixed_score = _best_score(cache)
                control = Outcome(req, origin, destination)
                other, _, _ = self._candidates(
                    control,
                    sim,
                    paths,
                    dc,
                    approaches,
                    dc_only=True,
                    reuse=cache,
                    shared=shared,
                )
                cache.update(other)
                outcome.diagnostics["dc_comparison"] = {
                    "mixed_score": mixed_score,
                    "dc_score": _best_score(other),
                    "extra_evaluations": len(cache) - previous,
                    "reused_evaluations": len(other) - (len(cache) - previous),
                }
        if req.deadline_validation is not None and any(
            map(_admissible, cache.values())
        ):
            outcome.diagnostics["deadline_validation"] = sim.validate_deadlines(
                cache.values()
            )
        outcome.alternatives = frontier(cache.values(), for_display=True)
        if sim.weather:
            for option in outcome.alternatives:
                sim.describe_energy(option)
        failures = Counter(ev["status"] for ev in cache.values())
        outcome.diagnostics = {
            **outcome.diagnostics,
            "settled": settled,
            "distinct_paths": len({ids.tobytes() for ids in paths.values()}),
            "evaluations": len(cache),
            "statuses": dict(failures),
            "station_search_minutes_found_retained": counts,
        }
        if outcome.alternatives:
            outcome.status = "ok"
        elif failures["deadline_uncertain"]:
            outcome.status = "deadline_uncertain"
        elif failures["late"]:
            outcome.status = "deadline"
        elif req.max_stops == 0:
            outcome.status = "range_without_charging"
        elif req.conditions:
            # The additive witness search uses nominal road weights. Failure
            # under those weights cannot certify weather-aware infeasibility.
            outcome.status = "search_exhausted"
        elif witness and witness.status == "exhausted":
            outcome.status = "range_unreachable"
        elif witness and witness.status == "stop_limit":
            outcome.status = "stop_limit"
        return outcome

    def _candidates(
        self,
        outcome,
        sim,
        paths,
        sites,
        approaches,
        *,
        dc_only=False,
        reuse=None,
        shared=None,
    ):
        """Generate plans for one station inventory using shared road routes."""
        n = self.network
        req, origin, destination = outcome.request, outcome.origin, outcome.destination
        driving = sim.driving
        diversion = driving.diversion
        cache = {}

        def evaluate(legs, *, fixed=False):
            if sim.weather and not fixed:
                legs = sim.adjust_targets(legs)
            key = tuple(
                (leg.station, leg.target, leg.mode, leg.cruise, leg.arcs.tobytes())
                for leg in legs
            )
            if reuse is not None and key in reuse:
                cache[key] = reuse[key]
            if key not in cache:
                for leg in legs:
                    u = leg.station.node if leg.station else origin
                    v = leg.destination.node if leg.destination else destination
                    n.check_path(u, v, leg.arcs)
                cache[key] = sim.run(legs)
                ev = cache[key]
                if (
                    diversion
                    and ev["status"] == "ok"
                    and not diversion.accepts(ev, req)
                ):
                    ev.data["status"] = "fallback"
                cache[key].data["mean_arrival_local"] = sim.clock.arrival(
                    n.coords[destination], cache[key]["minutes"]
                )
            return cache[key]

        def direct(path, mode):
            return evaluate((Leg(None, req.battery, mode, path, None),))

        refs = outcome.baselines
        refs["fastest_road"] = direct(paths["time"], "normal")
        refs["efficient_road"] = direct(paths["energy"], "eco")
        for policy in ("full", "fixed80", "normal"):
            refs[policy] = (
                refs["fastest_road"]
                if refs["fastest_road"]["status"] != "range"
                else None
            )
        distinct = {ids.tobytes(): ids for ids in paths.values()}
        needs_charge = []
        for path in distinct.values():
            for mode in MODES:
                ev = direct(path, mode)
                if mode == "normal" and (ev["status"] == "range" or diversion):
                    needs_charge.append(path)

        counts = []
        fastest_corridor = None
        if req.max_stops != 0 and sites and needs_charge:
            nearby = ()
            for budget in (12.0, 35.0):
                for path in needs_charge:
                    options = None
                    if shared is not None:
                        key = (budget, path.tobytes())
                        if dc_only:
                            options = shared.detours.pop(key, None)
                    corridor = Corridor(
                        n,
                        origin,
                        path,
                        driving,
                        sites,
                        budget,
                        approaches,
                        options=options,
                    )
                    if shared is not None and not dc_only:
                        shared.detours[key] = [
                            (rank, b)
                            for rank, b in corridor.options
                            if not b.station.is_ac
                        ]
                    counts.append(
                        [budget, corridor.available, len(corridor.branches) - 2]
                    )
                    fastest = np.array_equal(path, paths["time"])
                    policies = ["mixed", "eco"]
                    if fastest:
                        nearby = corridor.nearby
                        if diversion is None and (
                            req.station_links or req.via_minutes is not None
                        ):
                            fastest_corridor = corridor
                        policies.extend(("normal", "fixed80", "full"))
                    for policy in policies:
                        plans = corridor.solve(policy)
                        for legs in plans:
                            ev = evaluate(legs, fixed=policy in ("fixed80", "full"))
                            if fastest and policy in refs:
                                previous = refs[policy]
                                key = "score" if policy == "normal" else "minutes"
                                if previous is None or (
                                    ev["status"] != "ok",
                                    ev[key],
                                ) < (previous["status"] != "ok", previous[key]):
                                    refs[policy] = ev
                if any(_admissible(ev) for ev in cache.values()):
                    break

            if (
                diversion is None
                and refs["fastest_road"]["status"] == "range"
                and hasattr(n, "departures")
            ):
                fastest = refs["fastest_road"]
                if dc_only and shared is not None and shared.finalists is not None:
                    proposals = shared.finalists
                else:
                    dc_finalists = None
                    if shared is not None and not dc_only and fastest["drive"] <= 60:
                        # Longer drives use corridor sites. The DC pass can
                        # require a different corridor budget in that case.
                        dc_finalists = shared.finalists = []
                    proposals, stats = one_stop(
                        n,
                        origin,
                        destination,
                        driving,
                        sites,
                        fastest,
                        nearby,
                        dc_finalists=dc_finalists,
                    )
                    if stats:
                        outcome.diagnostics["one_stop"] = stats
                for legs in proposals:
                    evaluate(legs)

        # A corridor may miss a required charging detour. The continental
        # engine can search the whole graph independently of the corridors.
        # An active incident has a different first-leg budget.
        witness = None
        if (
            diversion is None
            and hasattr(n, "energy_path")
            and not any(_admissible(ev) for ev in cache.values())
        ):
            # At the same junction a lower-power charger with shorter
            # access can be the only reachable option.
            nearest = self._sites(req, shortest_access=True, dc_only=dc_only)
            witness = find_witness(n, origin, destination, driving, nearest)
            outcome.diagnostics["range_search"] = {
                "status": witness.status,
                "settled": witness.settled,
                "minimum_stops": len(witness.stations)
                if witness.status == "ok"
                else None,
            }
            proposals = witness_plans(n, origin, destination, driving, nearest, witness)
            for legs in proposals:
                evaluate(legs)
            if (
                sim.weather
                and proposals
                and nearest
                and req.max_stops != 0
                and not any(_admissible(ev) for ev in cache.values())
                and evaluate(proposals[0])["status"] == "range"
            ):
                attempts = outcome.diagnostics["range_search"]["weather_retries"] = []
                for retry in weather_retries(
                    sim, origin, destination, nearest, proposals[0], attempts
                ):
                    for legs in retry:
                        evaluate(legs)
                    if any(_admissible(ev) for ev in cache.values()):
                        break

        # Leave the fixed-SOC references unchanged. Refine only a bounded
        # set of finalists and rescore from scratch, including every constraint.
        candidates, leaders = _refinement_candidates(cache.values(), req)
        for ev in candidates:
            if ev["stops"] >= 2:
                evaluate(refine_targets(ev, driving))
        # Slowing down can avoid charging deep into the taper. Try all cruise
        # policies between chargers on the leading station sequences.
        for lead in leaders:
            if lead["stops"] < 2:
                continue
            for mode in MODES:
                if any(leg.mode != mode for leg in lead.legs[1:-1]):
                    evaluate(refine_targets(lead, driving, network=n, between=mode))
        if any(lead["stops"] >= 2 for lead in leaders):
            best = min(
                (ev for ev in cache.values() if _admissible(ev)),
                key=lambda ev: ev["score"],
                default=None,
            )
            if best:
                for legs in adjacent_targets(best, driving):
                    evaluate(legs)
        # Direct connections can remove unnecessary travel between two
        # branches of a corridor. Never replace the original feasible plan.
        if diversion is None:
            best = min(
                (ev for ev in cache.values() if _admissible(ev)),
                key=lambda ev: ev["score"],
                default=None,
            )
            if best and best["stops"]:
                for legs in reconnect(n, origin, destination, driving, best.legs):
                    alternative = evaluate(legs)
                    if alternative["stops"] >= 2:
                        evaluate(refine_targets(alternative, driving))
        if req.adaptive_speed:
            # Freeze the original choices. A leg that is too long at one
            # uniform speed can be feasible at a mix of cruising speeds.
            previous = len(cache)
            best_before = _best_score(cache)
            visits, _ = _refinement_candidates(
                [ev for ev in cache.values() if ev["stops"]], req
            )
            seeds = [direct(path, "normal") for path in distinct.values()]
            for ev in [*seeds, *visits]:
                for legs in refine_speeds(n, driving, ev):
                    proposal = evaluate(legs)
                    if proposal["stops"] >= 2 and proposal["status"] in ("ok", "late"):
                        evaluate(refine_targets(proposal, driving))
            outcome.diagnostics["adaptive_speed"] = {
                "seeds": len(seeds) + len(visits),
                "extra_evaluations": len(cache) - previous,
                "original_score": best_before,
            }

        def score_links(plans, *, refine_grid):
            extra = [evaluate(legs) for legs in plans]
            for ev in extra.copy():
                if ev["stops"] >= 2:
                    extra.append(evaluate(refine_targets(ev, driving)))
            if req.adaptive_speed:
                seeds, _ = _refinement_candidates(extra, req)
                for ev in seeds:
                    for legs in refine_speeds(n, driving, ev):
                        proposal = evaluate(legs)
                        extra.append(proposal)
                        if proposal["stops"] >= 2:
                            extra.append(evaluate(refine_targets(proposal, driving)))
            if refine_grid and req.charge_step is not None:
                seeds, _ = _refinement_candidates(extra, req)
                for ev in seeds:
                    evaluate(joint_targets(n, driving, ev.legs))

        def link_stations(links, *, through=False):
            previous = len(cache)
            best_before = _best_score(cache)
            comparison = {}
            if links:
                # A wider graph can evict a promising label. Refine the
                # original station set independently on the shared roads.
                if through and links.original_predecessors is not None:
                    score_links(
                        links.solve(predecessors=links.original_predecessors),
                        refine_grid=through,
                    )
                    comparison = {
                        "initial_sites": links.original_sites,
                        "initial_score": _best_score(cache),
                    }
                score_links(links.solve(), refine_grid=through)
            return {
                "original_score": best_before,
                **comparison,
                "sites": len(links.branches) - 2 if links else 0,
                "road_searches": links.searches + (2 if through else 0) if links else 0,
                "direct_legs": len(links.paths) if links else 0,
                "extra_evaluations": len(cache) - previous,
            }

        station_links = None
        if req.station_links:
            station_links = StationLinks(fastest_corridor) if fastest_corridor else None
            outcome.diagnostics["station_links"] = link_stations(station_links)
        if req.charge_step is not None:
            previous = len(cache)
            best_before = _best_score(cache)
            visits, _ = _refinement_candidates(
                [ev for ev in cache.values() if ev["stops"]], req
            )
            for ev in visits:
                evaluate(joint_targets(n, driving, ev.legs))
            outcome.diagnostics["charge_grid"] = {
                "original_score": best_before,
                "seeds": len(visits),
                "extra_evaluations": len(cache) - previous,
            }
        if req.via_minutes is not None:
            # Run this after all existing refinements. A new charger cannot
            # displace the control from its earlier charge or speed search.
            links = None
            if fastest_corridor and (not witness or witness.status == "ok"):
                links = StationLinks(fastest_corridor, via_sites=sites)
            outcome.diagnostics["via"] = {
                **link_stations(links, through=True),
                "eligible": links.eligible if links else 0,
            }
        # A faster three-stop prefix can evict a slower two-stop prefix
        # before adaptive speeds are tried. Refine both groups independently
        # after preserving all earlier results, using the same road paths.
        if station_links and req.max_stops is None:
            previous = len(cache)
            original_score = _best_score(cache)
            score_links(station_links.grouped_plans(), refine_grid=True)
            outcome.diagnostics["stop_counts"] = {
                "original_score": original_score,
                "extra_evaluations": len(cache) - previous,
            }
        return cache, counts, witness
