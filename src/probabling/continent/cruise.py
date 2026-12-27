"""Auditable comparison of fixed cruise ceilings on a common set of roads."""

import math
from dataclasses import dataclass, replace
from itertools import pairwise, permutations

import numpy as np

from .driving import BASE, ENERGY, KM, Driving
from .energy import (
    Inventory,
    cdf,
    limit,
    moments,
    probability,
    quantile,
    standard_error,
)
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
        self.required = {}
        totals = d.path_totals(roads.network, list(roads.paths.values()), ["normal"])
        for (i, j), v in zip(roads.paths, totals, strict=True):
            value = v[0].copy()
            for s in (roads.sites[i], roads.sites[j]):
                if s:
                    value += d.approach(s.meters)
            self.rows[i, j] = value
        self.finals = {}
        self.evaluations = 0

    def demand(self, key):
        if not self.sim.weather:
            return self.rows[key][ENERGY]
        (leg,) = self.plan(key, [0.0])
        return self.sim.weather.demand(leg)

    def floor(self, key):
        """Whole SOC percent covering this leg alone, ignoring surplus."""
        if key not in self.required:
            self.required[key] = quantile(
                self.demand(key), self.req.energy_sigma, self.req.reach
            )
        return target_pct(self.required[key], self.req.capacity)

    def chance(self, energy, demand):
        return probability(limit(energy, demand), self.req.energy_sigma)

    def _final_target(self, prefix, key):
        """Raise the last stand-alone floor if the joint trip needs more."""
        req = self.req
        demand = self.demand(key)

        def enough(pct):
            end = prefix.advance(req.capacity * pct / 100, demand)
            return probability(end.safe, req.energy_sigma) + 1e-12 >= req.reach

        low = self.floor(key)
        if low > 100 or enough(low):
            return low
        high = 101
        while high - low > 1:
            mid = (low + high) // 2
            if enough(mid):
                high = mid
            else:
                low = mid
        return high

    def plan(self, indices, targets):
        r = self.roads
        return tuple(
            Leg(r.sites[i], target, "normal", r.paths[i, j], r.sites[j])
            for (i, j), target in zip(pairwise(indices), targets, strict=True)
        )

    def search(self):
        req = self.req
        sigma = req.energy_sigma
        for n in range(3):
            for stops in permutations(range(1, self.last), n):
                indices = (0, *stops, self.last)
                pairs = list(pairwise(indices))
                if any(k not in self.rows for k in pairs):
                    continue
                prefix = Inventory().advance(req.battery, self.demand(pairs[0]))
                if probability(prefix.safe, sigma) + 1e-12 < req.reach:
                    continue
                if n and self.floor(pairs[-1]) > 100:
                    continue
                # A departure floor must cover its own leg. Also test the
                # entire journey, accounting for shared weather and surplus.
                levels = range(self.floor(pairs[1]), 101) if n == 2 else [None]
                for level in levels:
                    targets = [req.battery]
                    state = prefix
                    if level is not None:
                        targets.append(req.capacity * level / 100)
                        state = state.advance(targets[-1], self.demand(pairs[1]))
                        if probability(state.safe, sigma) + 1e-12 < req.reach:
                            continue
                    if n:
                        last = self._final_target(state, pairs[-1])
                        if last > 100:
                            continue
                        targets.append(req.capacity * last / 100)
                    result = self.sim.run(self.plan(indices, targets))
                    self.evaluations += 1
                    if result["status"] != "ok":
                        continue
                    current = self.finals.get(stops)
                    if current is None or result["score"] < current["score"]:
                        self.finals[stops] = result
        return min(self.finals.values(), key=lambda ev: ev["score"], default=None)

    def choices(self, best, *, replay=None):
        """Compare every next waypoint from each prefix of the winning trip.

        Keep earlier departures fixed for the reach calculation. For comparing
        complete plans, allow a different target at the current charging site.
        There are at most two charging visits, so no earlier charging decision
        needs revision before the last stop.
        """
        r = self.roads
        audit = replay or self
        if replay and (
            replay.roads is not r
            or replay.mph != self.mph
            or replace(replay.req, samples=self.req.samples, seed=self.req.seed)
            != self.req
        ):
            raise ValueError("A replay can change only the sample count and seed")
        # Freeze the search rankings. A new random stream measures each
        # shortlisted plan without changing how it was originally selected.
        checked = {}

        def measure(proposal):
            if replay is None:
                return proposal
            key = id(proposal)
            if key not in checked:
                checked[key] = replay.sim.run(proposal.legs)
            return checked[key]

        selected = next(stops for stops, ev in self.finals.items() if ev is best)
        decisions = []
        prefix = Inventory()
        sigma = self.req.energy_sigma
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
                demand = audit.demand((source, j))
                state = prefix.advance(departure, demand)
                per_state = cdf(state.safe, sigma)
                cumulative = float(np.mean(per_state))
                full = self.chance(self.req.capacity, demand)
                mean, sd = moments(demand, sigma)
                required = audit.floor((source, j))
                row.update(
                    km=leg[KM],
                    kwh=mean,
                    kwh_sd=sd,
                    margin_sd=(departure - mean) / sd if sd else None,
                    required_pct=required,
                    required_kwh=audit.required[source, j],
                    reach=cumulative / prefix_chance,
                    cumulative_reach=cumulative,
                    full_reach=full,
                )
                if self.sim.weather:
                    # Delta-method SE for a ratio with the same weather draws.
                    error = standard_error(
                        per_state - row["reach"] * cdf(prefix.safe, sigma)
                    )
                    row["reach_mc_se"] = (
                        error / prefix_chance if error is not None else None
                    )
                if j != self.last:
                    row["direct_finish_full"] = self.chance(
                        self.req.capacity, audit.demand((j, self.last))
                    )

                def follows(stops, j=j, visited=visited):
                    return (
                        stops == visited
                        if j == self.last
                        else stops[: len(visited) + 1] == (*visited, j)
                    )

                candidates = [ev for stops, ev in self.finals.items() if follows(stops)]
                if candidates:
                    proposal = min(candidates, key=lambda ev: ev["score"])
                    winner = measure(proposal)
                    row.update(
                        search_score=proposal["score"],
                        search_reach=proposal["reach"],
                        replay_status=winner["status"],
                        minutes=winner["minutes"],
                        score=winner["score"],
                        minutes_sd=winner.data.get("minutes_sd"),
                        euros=winner["euros"],
                        stops=winner["stops"],
                        pause=winner["pause"],
                        plan_reach=winner["reach"],
                        departure_pct=round(
                            100 * winner.legs[pos].target / self.req.capacity, 6
                        ),
                        itinerary=[leg.station.name for leg in winner.legs[1:]],
                    )
                    if j != self.last:
                        session = winner["legs"][pos + 1]["station"]
                        row.update(
                            stop_minutes=session["minutes"],
                            stop_minutes_sd=session.get("minutes_sd"),
                            probability_of_charging=session["probability_of_charging"],
                            charge_to_pct=round(
                                100 * session["target_kwh"] / self.req.capacity, 6
                            ),
                        )
                    row["reason"] = "selected" if row["chosen"] else "higher_cost"
                elif (full if pos else cumulative) + 1e-12 < self.req.reach:
                    row["reason"] = "insufficient_range"
                else:
                    row["reason"] = "no_feasible_finish"
            chosen = next(a for a in alternatives if a["chosen"])
            prefix = prefix.advance(departure, audit.demand((source, next_site)))
            prefix_chance = chosen["cumulative_reach"]
            decisions.append(
                {
                    "from": r.sites[source].name if source else "start",
                    "target_pct": round(100 * departure / self.req.capacity, 6),
                    "options": alternatives,
                }
            )
        if abs(prefix_chance - measure(best)["reach"]) > 1e-10:
            raise ValueError("Decision probabilities differ from the simulator")
        return decisions

    def summary(self, best, *, replay_samples=32768):
        """Independent holdout of the winner and every next-waypoint decision."""
        req = replace(self.req, seed=self.req.seed + 17777, samples=replay_samples)
        replay = Comparison(self.roads, req, self.mph)
        check = replay.sim.run(best.legs)
        return {
            "mph": self.mph,
            "evaluations": self.evaluations,
            "feasible_sequences": len(self.finals),
            "search": {k: best[k] for k in ("minutes", "score", "reach", "stops")},
            "decisions": self.choices(best, replay=replay),
            "replay": check.data,
            "replay_samples": req.samples,
            "replay_seed": req.seed,
            "fastest_minutes": min(ev["minutes"] for ev in self.finals.values()),
            "by_count": {
                str(n): min(
                    (ev["minutes"] for ev in self.finals.values() if ev["stops"] == n),
                    default=None,
                )
                for n in range(3)
            },
        }
