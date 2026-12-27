"""Optional direct road searches between alternative charging stops."""

import numpy as np

from .driving import BASE, DELAY, ENERGY, MODES
from .graph import cost
from .search import OrderedStops, _minutes


def select(corridor):
    """Keep both a low-access site and a fast-charging site per energy interval.

    Use the original road only to order the candidates. The actual legs can
    take entirely different directed roads, including a different off-ramp.
    """
    driver = corridor.driving
    req = driver.req
    energy = corridor.prefix["eco"][:, ENERGY]
    interval = 0.1 * req.capacity / driver.factor
    groups = {}
    for rank, branch in corridor.options:
        group = int(energy[branch.enter] / interval)
        groups.setdefault(group, []).append((rank, branch.access_minutes, branch))
    selected = {}
    for candidates in groups.values():
        for k in (0, 1):
            branch = min(candidates, key=lambda x, k=k: x[k])[2]
            selected[branch.station.node] = branch
    return sorted(selected.values(), key=lambda b: (b.enter, b.leave, b.station.node))


class StationLinks(OrderedStops):
    """A forward graph of direct fastest roads between candidate sites.

    Each search produces paths to all later sites in an energy window.
    The window and time budget are heuristics. The original search and
    its feasibility check are retained independently.
    """

    distinct_endings = 8

    def __init__(self, corridor):
        self.driving = driver = corridor.driving
        self.req = req = driver.req
        self.branches = [
            corridor.branches[0],
            *select(corridor),
            corridor.branches[-1],
        ]
        self.potential = [None] + [
            _minutes(req.charging(b.station)) for b in self.branches[1:-1]
        ]
        self.predecessors = [[] for _ in self.branches]
        self.paths = {}
        self.totals = {}
        self.searches = 0
        if len(self.branches) <= 2:
            return

        network = corridor.network
        # A charging station at the origin can be visited even at zero SOC.
        nodes = [
            corridor.origin,
            *(b.station.node for b in self.branches[1:-1]),
            int(corridor.vertices[-1]),
        ]
        positions = [b.enter for b in self.branches]
        prefix = corridor.prefix["normal"][positions]
        minutes = (
            prefix[:, BASE]
            + prefix[:, DELAY] * driver.slowdown[int(req.departure_hour)]
        )
        energy = corridor.prefix["eco"][positions, ENERGY]
        access = [
            driver.approach(b.station.meters if b.station else 0) for b in self.branches
        ]
        # A destination need not be a retained junction. A single backwards
        # sweep to all potential last stops keeps every target in the shortcut
        # graph. Check the original per-source time windows after that sweep.
        final = len(nodes) - 1
        last = [
            i
            for i in range(1, final)
            if energy[final] <= energy[i] + 1.5 * req.capacity / driver.factor + 1e-10
        ]
        arrivals = {}
        if last:
            limit = float(minutes[final] - minutes[last[0]] + 2 * corridor.budget)
            arrivals = network.departures(
                nodes[final], [nodes[i] for i in last], driver.time, limit
            )
            self.searches += 1
        for i, u in enumerate(nodes[:-1]):
            if i and not self.predecessors[i]:
                continue
            supply = req.capacity if i else req.battery
            horizon = energy[i] + 1.5 * supply / driver.factor
            end = int(np.searchsorted(energy, horizon + 1e-10, side="right"))
            targets = range(i + 1, min(final, end))
            reached, roads = [], []
            if targets and (not i or req.max_stops != 1):
                limit = float(minutes[targets[-1]] - minutes[i] + 2 * corridor.budget)
                self.searches += 1
                paths = network.approaches(
                    u, [nodes[j] for j in targets], driver.time, limit
                )
                reached = [j for j in targets if nodes[j] in paths]
                roads = [np.asarray(paths[nodes[j]], dtype=np.uint32) for j in reached]
            if i and u in arrivals:
                ids = np.asarray(arrivals[u], dtype=np.uint32)
                limit = minutes[final] - minutes[i] + 2 * corridor.budget
                if cost(driver.time, network.arcs[ids]).sum() <= limit + 1e-10:
                    reached.append(final)
                    roads.append(ids)
            totals = driver.path_totals(network, roads, MODES)
            for j, ids, rows in zip(reached, roads, totals, strict=True):
                values = rows + access[i] + access[j]
                if values[:, ENERGY].min() * driver.factor > supply + 1e-10:
                    continue
                self.predecessors[j].append(i)
                self.paths[i, j] = ids
                for mode, value in zip(MODES, values, strict=True):
                    self.totals[i, j, mode] = value

    def leg_path(self, i, j):
        return self.paths[i, j]

    def leg_cost(self, i, j, mode):
        return self.totals[i, j, mode]
