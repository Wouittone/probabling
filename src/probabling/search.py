"""Reference solvers and bounded route/profile/station enumeration."""

from time import perf_counter

import networkx as nx

from .model import PROFILES, Plan, Scenarios, segment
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
            # One possible stop. Preserve the incoming road through the station.
            for station in self.net.stations:
                if station in (start, end):
                    continue
                for metric in ("time", "energy"):
                    tick = perf_counter()
                    try:
                        first = self.path(start, station, metric)
                        last = self.path(station, end, metric, incoming=first[-1])
                    except nx.NetworkXNoPath:
                        continue
                    if metric == "time":
                        fast_ms += 1000 * (perf_counter() - tick)
                    for profile in PROFILES:
                        plan = Plan(first + last, profile)
                        direct = add(plan)
                        if direct.status == "range":
                            direct = add(Plan(plan.path, profile, (len(first),)))
                        if metric == "time" and profile == "normal":
                            fast.append(direct)
            baselines["Via Dijkstra"] = (
                min(fast, key=lambda r: (r.status != "ok", r.minutes)),
                fast_ms,
            )
        return baselines, list(evaluated.values()), 1000 * (perf_counter() - started)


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
