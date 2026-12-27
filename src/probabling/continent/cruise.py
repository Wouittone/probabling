"""Auditable comparison of fixed cruise ceilings on a common set of roads."""

import math
from dataclasses import dataclass, replace
from itertools import pairwise, permutations

import numpy as np

from ..model import reliability
from .driving import BASE, ENERGY, KM, Driving
from .search import Leg
from .simulate import Simulation
from .stations import Station


@dataclass
class Roads:
    """Fixed directed road paths between endpoints and the selected station sites."""

    network: object
    nodes: list[int]
    sites: list[Station | None]
    paths: dict
    detours: dict
    snap_m: tuple

    @classmethod
    def build(cls, network, origin, destination, req, sites, allowance):
        start, a = network.snap(origin)
        end, b = network.snap(destination)
        d = Driving(req)
        direct = network.route(start, end, d.time, bounds=(1, 0))
        if not math.isfinite(direct.weight) or not 0 <= allowance < math.inf:
            raise ValueError(
                "A connected road pair and finite detour allowance are required"
            )
        budget = direct.weight + allowance
        costs = network.via(start, end, sites, d.time, budget)
        options = []
        for site, (first, last) in zip(sites.values(), costs, strict=True):
            detour = first + last + 2 * d.approach(site.meters)[BASE] - direct.weight
            if detour <= allowance + 1e-8:
                options.append((first, site.name, site, max(0.0, float(detour))))
        options.sort()
        stops = [None, *(entry[2] for entry in options), None]
        detours = {entry[1]: entry[3] for entry in options}
        nodes = [start, *(s.node for s in stops[1:-1]), end]
        last = len(nodes) - 1
        paths = {(0, last): direct.arcs}
        # Use the same fastest roads for every speed and query each source once.
        # All inter-site directions are allowed, even if they involve backtracking.
        for i, u in enumerate(nodes[:-1]):
            targets = {v: j for j, v in enumerate(nodes[1:-1], 1) if i != j}
            if targets:
                for v, ids in network.approaches(
                    u, targets, d.time, 2 * budget
                ).items():
                    paths[i, targets[v]] = np.asarray(ids, dtype=np.uint32)
        if options:
            incoming = network.departures(end, nodes[1:-1], d.time, budget)
            for i, v in enumerate(nodes[1:-1], 1):
                paths[i, last] = np.asarray(incoming[v], dtype=np.uint32)
        for (i, j), arcs in paths.items():
            network.check_path(nodes[i], nodes[j], arcs)
        return cls(network, nodes, stops, paths, detours, (a, b))


def target_pct(required, capacity):
    return math.ceil(100 * required / capacity - 1e-10)


class Comparison:
    """Enumerate zero, one and two stops with an explicit charge policy."""

    def __init__(self, roads, req, mph):
        if req.max_stops != 2 or req.deviation_km or req.mode != "neutral":
            raise ValueError("Use a two-stop cap, strict fallback and neutral risk")
        self.roads = roads
        self.req = req
        self.mph = mph
        self.driver = d = Driving(req, cruise_mph=mph)
        self.sim = Simulation(roads.network, d)
        self.last = len(roads.nodes) - 1
        self.rows = {}
        self.targets = {}
        totals = d.path_totals(roads.network, list(roads.paths.values()), ["normal"])
        for (i, j), v in zip(roads.paths, totals, strict=True):
            value = v[0].copy()
            for s in (roads.sites[i], roads.sites[j]):
                if s:
                    value += d.approach(s.meters)
            self.rows[i, j] = value
            self.targets[i, j] = target_pct(
                d.required(value[ENERGY], value[KM]), req.capacity
            )
        self.finals = {}
        self.evaluations = 0

    def chance(self, energy, demand):
        return reliability(energy, demand, self.req.energy_sigma)

    def plan(self, indices, targets):
        r = self.roads
        return tuple(
            Leg(r.sites[i], target, "normal", r.paths[i, j], r.sites[j])
            for (i, j), target in zip(pairwise(indices), targets, strict=True)
        )

    def search(self, *, step=1):
        req = self.req
        for n in range(3):
            for stops in permutations(range(1, self.last), n):
                indices = (0, *stops, self.last)
                pairs = list(pairwise(indices))
                if any(k not in self.rows for k in pairs):
                    continue
                need = self.rows[pairs[0]][ENERGY]
                if self.chance(req.battery, need) + 1e-12 < req.reach:
                    continue
                floors = [self.targets[k] for k in pairs[1:]]
                if any(p > 100 for p in floors):
                    continue
                # The final charge need only cover the destination. At the
                # earlier site compare every whole percent up to a full pack.
                levels = [None] if n < 2 else range(floors[0], 101, step)
                for level in levels:
                    if level is not None:
                        floors[0] = level
                    targets = [req.battery, *(req.capacity * p / 100 for p in floors)]
                    result = self.sim.run(self.plan(indices, targets))
                    self.evaluations += 1
                    if result["status"] != "ok":
                        continue
                    current = self.finals.get(stops)
                    if current is None or result["score"] < current["score"]:
                        self.finals[stops] = result
        if not self.finals:
            return None
        return min(self.finals.values(), key=lambda ev: ev["score"])

    def choices(self, best):
        """Compare every next waypoint from each prefix of the winning trip.

        Keep earlier departures fixed for the reach calculation. For comparing
        complete plans, allow a different target at the current charging site.
        There are at most two charging visits, so no earlier charging decision
        needs revision before the last stop.
        """
        r = self.roads
        selected = next(stops for stops, ev in self.finals.items() if ev is best)
        decisions = []
        prefix_chance = 1.0
        for pos, (source, next_site) in enumerate(pairwise((0, *selected, self.last))):
            visited = selected[:pos]
            departure = best.legs[pos].target
            alternatives = []
            for j in range(1, self.last + 1):
                if j in visited or (pos == 2 and j != self.last):
                    continue
                row = {
                    "id": r.sites[j].name if j != self.last else "end",
                    "chosen": j == next_site,
                }
                alternatives.append(row)
                if (source, j) not in self.rows:
                    row["reason"] = "outside_path_budget"
                    continue
                leg = self.rows[source, j]
                demand = leg[ENERGY]
                # Surplus from any prior target may exceed the current floor.
                # All legs share one lognormal energy multiplier.
                chances = [self.chance(departure, demand)]
                total = demand
                for earlier in range(pos - 1, -1, -1):
                    total += best["legs"][earlier]["kwh"]
                    chances.append(self.chance(best.legs[earlier].target, total))
                cumulative = min(prefix_chance, max(chances))
                full = self.chance(self.req.capacity, demand)
                row.update(
                    km=leg[KM],
                    kwh=demand,
                    required_pct=self.targets[source, j],
                    reach=cumulative / prefix_chance,
                    cumulative_reach=cumulative,
                    full_reach=full,
                )
                if j != self.last:
                    row["direct_finish_full"] = self.chance(
                        self.req.capacity, self.rows[j, self.last][ENERGY]
                    )

                def follows(stops, j=j, visited=visited):
                    return (
                        stops == visited
                        if j == self.last
                        else stops[: len(visited) + 1] == (*visited, j)
                    )

                candidates = [ev for stops, ev in self.finals.items() if follows(stops)]
                if candidates:
                    winner = min(candidates, key=lambda ev: ev["score"])
                    row.update(
                        minutes=winner["minutes"],
                        score=winner["score"],
                        stops=winner["stops"],
                        pause=winner["pause"],
                        plan_reach=winner["reach"],
                        departure_pct=round(
                            100 * winner.legs[pos].target / self.req.capacity, 6
                        ),
                        itinerary=[leg.station.name for leg in winner.legs[1:]],
                    )
                    row["reason"] = "selected" if row["chosen"] else "higher_cost"
                elif (full if pos else cumulative) + 1e-12 < self.req.reach:
                    row["reason"] = "insufficient_range"
                else:
                    row["reason"] = "no_feasible_finish"
            chosen = next(a for a in alternatives if a["chosen"])
            prefix_chance = chosen["cumulative_reach"]
            decisions.append(
                {
                    "from": r.sites[source].name if source else "start",
                    "target_pct": round(100 * departure / self.req.capacity, 6),
                    "options": alternatives,
                }
            )
        if abs(prefix_chance - best["reach"]) > 1e-10:
            raise ValueError("Decision probabilities differ from the simulator")
        return decisions

    def summary(self, best):
        r = self.roads
        req = self.req
        replay = replace(req, seed=req.seed + 17777, samples=32768)
        check = Simulation(r.network, Driving(replay, cruise_mph=self.mph)).run(
            best.legs
        )
        paths = []
        for leg in best.legs:
            start = r.nodes[0] if not leg.station else leg.station.node
            ids = r.network.vertices(start, leg.arcs)
            paths.append((r.network.coords[ids] / 1e7).tolist())
        return {
            "mph": self.mph,
            "evaluations": self.evaluations,
            "feasible_sequences": len(self.finals),
            "best": best.data,
            "decisions": self.choices(best),
            "paths": paths,
            "replay": {
                k: check[k]
                for k in ("minutes", "drive", "pause", "p95", "score", "reach")
            },
            "fastest_minutes": min(ev["minutes"] for ev in self.finals.values()),
            "by_count": {
                str(n): min(
                    (ev["minutes"] for ev in self.finals.values() if ev["stops"] == n),
                    default=None,
                )
                for n in range(3)
            },
        }
