"""Optional direct road searches between alternative charging stops."""

from dataclasses import dataclass

import numpy as np

from .driving import BASE, DELAY, ENERGY, MODES
from .graph import cost
from .search import Branch, OrderedStops, _minutes, station_rank


@dataclass(frozen=True)
class Position:
    branch: Branch
    minutes: float
    energy: float


def via_options(corridor, sites, times, energy):
    """Consider each compatible site as a waypoint between the endpoints.

    Site progress splits its extra driving evenly before and after the
    visit. This gives a continuous ordering, even on a different road.
    The projected energy only limits the search for potential neighbors.
    """
    driver = corridor.driving
    req = driver.req
    total = float(times[-1])
    limit = total + req.via_minutes + 1e-8
    costs = corridor.network.via(
        corridor.origin, int(corridor.vertices[-1]), sites, driver.time, limit
    )
    nodes = list(sites)
    options = []
    for index in np.flatnonzero(costs.sum(axis=1) <= limit):
        site = sites[nodes[index]]
        first, last = costs[index]
        # Driveways cost four minutes per km in each direction.
        extra = first + last + 2 * driver.approach(site.meters)[BASE] - total
        if extra > req.via_minutes + 1e-8:
            continue
        progress = max(0.0, min(total, (total + first - last) / 2))
        anchor = int(np.searchsorted(times, progress))
        branch = Branch(site, anchor, anchor, access_minutes=max(0.0, extra))
        projection = np.interp(progress, times, energy)
        options.append(Position(branch, progress, projection))
    return options


def select(driver, options):
    """Keep both a low-access site and a fast-charging site per energy interval."""
    req = driver.req
    interval = 0.1 * req.capacity / driver.factor
    groups = {}
    for option in options:
        b = option.branch
        group = int(option.energy / interval)
        rank = station_rank(req, b.station, b.access_minutes)
        groups.setdefault(group, []).append((rank, b.access_minutes, option))
    selected = {}
    for candidates in groups.values():
        for k in (0, 1):
            option = min(candidates, key=lambda x, k=k: x[k])[2]
            selected[option.branch.station.node] = option
    return sorted(
        selected.values(),
        key=lambda x: (
            x.minutes,
            x.branch.enter,
            x.branch.leave,
            x.branch.station.node,
        ),
    )


class StationLinks(OrderedStops):
    """A forward graph of direct fastest roads between candidate sites.

    Each search produces paths to all later sites in an energy window.
    The window and time budget are heuristics. The original search and
    its feasibility check are retained independently.
    """

    distinct_endings = 8

    def __init__(self, corridor, *, via_sites=None):
        self.driving = driver = corridor.driving
        self.req = req = driver.req
        prefix = corridor.prefix["normal"]
        times = (
            prefix[:, BASE]
            + prefix[:, DELAY] * driver.slowdown[int(req.departure_hour)]
        )
        demand = corridor.prefix["eco"][:, ENERGY]
        if via_sites is None:
            options = [
                Position(b, times[b.enter], demand[b.enter])
                for _, b in corridor.options
            ]
            allowance = 2 * corridor.budget
        else:
            options = via_options(corridor, via_sites, times, demand)
            allowance = req.via_minutes + 1e-8
        self.eligible = len(options)
        positions = [
            Position(corridor.branches[0], 0, 0),
            *select(driver, options),
            Position(corridor.branches[-1], times[-1], demand[-1]),
        ]
        self.branches = [p.branch for p in positions]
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
        minutes = np.array([p.minutes for p in positions])
        energy = np.array([p.energy for p in positions])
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
            limit = float(minutes[final] - minutes[last[0]] + allowance)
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
                limit = float(minutes[targets[-1]] - minutes[i] + allowance)
                self.searches += 1
                paths = network.approaches(
                    u, [nodes[j] for j in targets], driver.time, limit
                )
                reached = [j for j in targets if nodes[j] in paths]
                roads = [np.asarray(paths[nodes[j]], dtype=np.uint32) for j in reached]
            if i and u in arrivals:
                ids = np.asarray(arrivals[u], dtype=np.uint32)
                limit = minutes[final] - minutes[i] + allowance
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
