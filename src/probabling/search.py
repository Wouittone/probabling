"""Reference solvers and bounded route/profile/station enumeration."""

from functools import cache
from time import perf_counter

import networkx as nx

from .model import PROFILES, Plan, Scenarios, energy_factor, segment
from .roads import distance


class Planner:
    def __init__(self, net):
        self.net = net
        self.arrivals = {}
        for i, edge in enumerate(net.edges):
            self.arrivals.setdefault(edge.end, []).append(i)
        self.weights = []
        for edge in net.edges:
            free, delay, _ = segment(edge, "normal")
            _, _, energy = segment(edge, "eco")
            self.weights.append(
                {
                    "time": free + delay,
                    "energy": energy,
                    "distance": edge.km,
                    "reliable": free + 2 * delay,
                }
            )

    def path(self, start, end, metric="time", astar=False, incoming=None):
        net = self.net
        if start == end:
            return ()
        # Virtual endpoints attach to segments without losing turn state.
        source = -1 if incoming is None else incoming
        target = -2
        g = net.graph
        if incoming is None:
            g.add_edges_from((source, j) for j in net.out[start])
        g.add_edges_from((j, target) for j in self.arrivals[end])

        def cost(_, j, data):
            return 0 if j == target else self.weights[j][metric]

        def heuristic(i, _):
            if i == target:
                return 0
            point = net.coords[start if i == source else net.edges[i].end]
            return distance(point, net.coords[end]) * 60 / 110

        try:
            if astar:
                route = nx.astar_path(g, source, target, heuristic, weight=cost)
            else:
                route = nx.dijkstra_path(g, source, target, weight=cost)
            return tuple(route[1:-1])
        finally:
            g.remove_node(target)
            if incoming is None:
                g.remove_node(source)

    def run(self, start, end, req):
        started = perf_counter()
        scenarios = Scenarios(req.seed)
        evaluated = {}

        def add(plan):
            if plan not in evaluated:
                evaluated[plan] = scenarios.evaluate(self.net, plan, req)
            return evaluated[plan]

        baselines = {}
        for name, metric, astar in [
            ("Dijkstra", "time", False),
            ("A*", "time", True),
            ("Eco Dijkstra", "energy", False),
        ]:
            tick = perf_counter()
            path = self.path(start, end, metric, astar)
            elapsed = 1000 * (perf_counter() - tick)
            baselines[name] = (
                add(Plan(path, "eco" if metric == "energy" else "normal")),
                elapsed,
            )
        paths = {p.path for p in evaluated}
        if start != end:
            for metric in ("distance", "reliable"):
                paths.add(self.path(start, end, metric))
            for path in sorted(paths):
                for profile in PROFILES:
                    add(Plan(path, profile))
            fast = [baselines["Dijkstra"][0]]
            fast_ms = baselines["Dijkstra"][1]
            limit = (
                req.max_stops if req.max_stops is not None else len(self.net.stations)
            )
            if limit:
                fast_ms += self._via_chargers(start, end, req, limit, add, fast)
            baselines["Via Dijkstra"] = (
                min(fast, key=lambda r: (r.status != "ok", r.minutes)),
                fast_ms,
            )
        return baselines, list(evaluated.values()), 1000 * (perf_counter() - started)

    def _via_chargers(self, start, end, req, limit, add, fast):
        """Expand reachable station chains one charging opportunity at a time."""
        stations = set(self.net.stations) - {start, end}
        factor = energy_factor(req)
        fast_ms = 0.0

        @cache
        def leg(incoming, target, metric):
            nonlocal fast_ms
            tick = perf_counter()
            node = start if incoming is None else self.net.edges[incoming].end
            try:
                return self.path(node, target, metric, incoming=incoming)
            except nx.NetworkXNoPath:
                return ()
            finally:
                if metric == "time":
                    fast_ms += 1000 * (perf_counter() - tick)

        @cache
        def demand(path, profile):
            return factor * sum(segment(self.net.edges[i], profile)[2] for i in path)

        # A label contains the incoming turn history, prior stop offsets,
        # profile, visited chargers and whether every leg was fastest-path.
        layer = [
            ((), (), profile, frozenset(), profile == "normal") for profile in PROFILES
        ]
        for _ in range(min(limit, len(stations))):
            following = {}
            for path, stops, profile, visited, is_fast in layer:
                available = req.capacity if path else req.battery
                incoming = path[-1] if path else None
                for station in sorted(stations - visited):
                    for metric in ("time", "energy"):
                        prefix = leg(incoming, station, metric)
                        if not prefix or demand(prefix, profile) > available:
                            continue
                        if any(self.net.edges[i].end == end for i in prefix):
                            continue
                        arrived = path + prefix
                        offsets = (*stops, len(arrived))
                        via_fast = is_fast and metric == "time"
                        extend = False
                        for objective in ("time", "energy"):
                            suffix = leg(prefix[-1], end, objective)
                            if not suffix:
                                continue
                            full = arrived + suffix
                            if not stops:
                                add(Plan(full, profile))
                            result = add(Plan(full, profile, offsets))
                            if via_fast and objective == "time":
                                fast.append(result)
                            if result.status != "ok":
                                extend = True
                        if not extend:
                            continue
                        # Merge equivalent arrival states within this depth.
                        # Keep a time-only label for the Via Dijkstra baseline.
                        key = (prefix[-1], profile, via_fast)
                        weight = sum(self.weights[i]["time"] for i in arrived)
                        if key not in following or weight < following[key][0]:
                            following[key] = (
                                weight,
                                (
                                    arrived,
                                    offsets,
                                    profile,
                                    visited | {station},
                                    via_fast,
                                ),
                            )
            layer = [label for _, label in following.values()]
            if not layer:
                break
        return fast_ms


def frontier(results):
    def criteria(r):
        return r.minutes, r.euros, r.score - r.generalized

    kept = []
    for r in sorted(results, key=lambda r: (r.score, r.minutes, r.euros)):
        if r.status != "ok":
            continue
        if any(
            all(a <= b for a, b in zip(criteria(other), criteria(r), strict=True))
            for other in kept
        ):
            continue
        kept.append(r)
    if len(kept) <= 3:
        return kept
    fastest = min(kept[1:], key=lambda r: r.minutes)
    cheapest = min((r for r in kept[1:] if r is not fastest), key=lambda r: r.euros)
    return [kept[0], fastest, cheapest]
