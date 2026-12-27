"""Directed station detours and a bounded energy/time label search.

A corridor is an ordered road path with optional branches to real chargers.
Each pair of non-overlapping branches defines a possible leg. The search
tries partial charging at the minimum reachable SOC and several upper levels.
"""

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from .driving import AC_EFFICIENCY, BASE, DELAY, ENERGY, KM, MODES, TOLLED
from .stations import Station


@dataclass(frozen=True)
class Leg:
    station: Station | None  # where this leg starts, None at origin
    target: float  # planned departure inventory in kWh
    mode: str
    arcs: np.ndarray
    destination: Station | None
    cruise: bytes = b""  # optional one-byte index into MODES per arc

    def __post_init__(self):
        if self.mode == "adaptive":
            if (
                not isinstance(self.cruise, bytes)
                or not self.cruise
                or len(self.cruise) != len(self.arcs)
                or max(self.cruise) >= len(MODES)
            ):
                raise ValueError("Expected one legal cruise mode per arc")
        elif self.cruise:
            raise ValueError("Per-arc cruise modes require an adaptive leg")

    def select(self, values):
        """Gather the same per-arc policy for timing, energy and reporting."""
        if self.mode != "adaptive":
            return values(self.mode)
        choices = np.frombuffer(self.cruise, dtype=np.uint8)
        all_modes = np.stack([values(mode) for mode in MODES], axis=1)
        return all_modes[np.arange(len(choices)), choices]


@dataclass(frozen=True)
class Branch:
    station: Station | None
    enter: int
    leave: int
    inbound: tuple[int, ...] = ()
    outbound: tuple[int, ...] = ()
    first_only: bool = False
    access_minutes: float = 0.0


@dataclass(slots=True)
class Label:
    remaining: float
    expected: float
    home: float
    minutes: float
    money: float
    stops: int
    score: float
    previous: "Label | None"
    source: int
    target: float
    mode: str


@lru_cache(maxsize=256)
def _minutes(integral):
    return tuple(integral.cumulative(np.linspace(0, 1, 1001)).tolist())


def _approximate(arr, energy, capacity):
    # Cheap screening at 0.1% SOC. The final time is integrated analytically.
    x = min(1000, max(0.0, energy * 1000 / capacity))
    i = min(999, int(x))
    return capacity * (arr[i] + (arr[i + 1] - arr[i]) * (x - i))


def station_rank(req, station, access):
    """Compare access time plus a reference purchase at the station's rated power."""
    return access + 60 * min(30, req.capacity / 2) / req.power_limit(station)


def _branches(network, vertices, sites, driving, budget):
    options = network.access(vertices, sites, driving.time, budget)
    # A one-way street may put the nearest return point behind the exit.
    # In that case also try a directed path back to the same turn state.
    pairs = [
        (node, int(vertices[i]))
        for node, i, j, *_ in options
        if j < i < len(vertices) - 1
    ]
    returns = (
        iter(network.bounded_routes(pairs, driving.time, budget * 2)) if pairs else None
    )
    selected = []
    for node, i, j, minutes, into, out in options:
        s = sites[node]
        if i >= len(vertices) - 1:
            continue
        if i > j:
            path = next(returns)
            if not math.isfinite(path.weight):
                continue
            j = i
            out = path.arcs.tolist()
            minutes += path.weight
        access = minutes + 2 * s.meters / 250
        rank = station_rank(driving.req, s, access)
        branch = Branch(s, i, j, tuple(into), tuple(out), access_minutes=access)
        selected.append((rank, branch))
    return selected


class OrderedStops:
    """Search charging labels on a directed acyclic graph of candidate visits.

    Each subclass prepares an ordered list of branches, their possible
    predecessors and the charging-time tables. Only the road geometry and
    its additive summary depend on how the sites are connected.
    """

    # Optional extra finalists ending at different charging sites.
    distinct_endings = 0

    def leg_cost(self, i, j, mode):
        raise NotImplementedError

    def leg_path(self, i, j):
        raise NotImplementedError

    def _plan(self, last):
        j = len(self.branches) - 1
        legs = []
        while last.previous is not None:
            i = last.source
            a, b = self.branches[i], self.branches[j]
            ids = self.leg_path(i, j)
            legs.append(Leg(a.station, last.target, last.mode, ids, b.station))
            last, j = last.previous, i
        return tuple(reversed(legs))

    def solve(self, policy="mixed", *, predecessors=None):
        """Return candidate legs, or an empty list when no label can finish."""
        limit = self.req.max_stops
        if predecessors is None:
            predecessors = self.predecessors
        plans = self._solve(policy, limit, predecessors)
        if limit:
            # Stratifying the beam by visit count protects short sequences.
            # It can also evict good labels from the ordinary SOC-only beam,
            # even if the corresponding finished route fits the user's cap.
            # Retain both sets and let the simulator deduplicate and rank.
            plans.extend(
                legs
                for legs in self._solve(policy, None, predecessors)
                if len(legs) - 1 <= limit
            )
        return plans

    def _solve(self, policy, limit, predecessors, *, group_stops=False):
        req = self.req
        # The full-recharge reference follows the same road path at normal
        # speed, optimizing mean time over its station branches.
        modes = {
            "full": ("normal",),
            "fixed80": ("normal",),
            "normal": ("normal",),
            "eco": ("eco",),
            "mixed": MODES,
        }[policy]
        origin = Label(
            req.battery,
            req.battery,
            self.driving.home_stock,
            0,
            0,
            0,
            0,
            None,
            0,
            0,
            "",
        )
        n = len(self.branches)
        cap = req.capacity
        slowdown = self.driving.slowdown.tolist()
        adjust = policy not in ("full", "fixed80")
        if adjust:
            levels = (cap * 0.40, cap * 0.65, cap * 0.8, cap)
        else:
            levels = (cap,) if policy == "full" else (cap * 0.8,)

        def departure(i, state, potential, target):
            # A stop's purchase, duration and departure hour are independent
            # of the next road. Share fixed targets across all onward legs.
            pause = fee = purchase = 0.0
            if i:
                purchase = max(0.0, target - state.expected)
                pause = (
                    req.connect
                    + req.queue
                    + _approximate(self.potential[i], state.expected + purchase, cap)
                    - potential
                )
                fee = req.session_fee + purchase * req.public_price / req.efficiency(
                    self.branches[i].station
                )
            minutes = state.minutes + pause
            entry = int(req.departure_hour + minutes / 60) % 24
            return (
                target,
                state.expected + purchase,
                minutes,
                state.money + fee,
                slowdown[entry],
            )

        def prepare(i, labels):
            result = []
            for state in labels:
                stops = state.stops + int(i != 0)
                if limit is not None and stops > limit:
                    continue
                potential = (
                    _approximate(self.potential[i], state.expected, cap) if i else 0
                )
                fixed = tuple(
                    departure(i, state, potential, target)
                    for target in (levels if i else (req.battery,))
                    if not i or target > state.remaining + 1e-8
                )
                result.append((state, stops, potential, fixed))
            return result

        states = [prepare(0, [origin])]
        for j in range(1, n):
            candidates = {}
            b = self.branches[j]
            for i in predecessors[j]:
                if self.driving.diversion and not i and j == n - 1:
                    continue
                if not states[i]:
                    continue
                a = self.branches[i]
                if i and a.station == b.station:
                    continue
                for mode in modes:
                    leg = self.leg_cost(i, j, mode)
                    if (
                        not i
                        and self.driving.diversion
                        and not self.driving.diversion.permits_first_leg(leg[KM], req)
                    ):
                        continue
                    energy, base, delay, tolls = (
                        float(leg[k]) for k in (ENERGY, BASE, DELAY, TOLLED)
                    )
                    needed = self.driving.required(energy, float(leg[KM]), first=i == 0)
                    if needed > (cap if i else req.battery) + 1e-10:
                        continue
                    minimum = min(cap, needed)
                    draw = energy * self.driving.factor
                    for state, stops, potential, fixed in states[i]:
                        options = fixed
                        if i and adjust and minimum > state.remaining + 1e-8:
                            # Try the exact minimum first to preserve ties.
                            options = (departure(i, state, potential, minimum), *fixed)
                        home_used = min(state.home, energy)
                        for target, stock, start, spent, ratio in options:
                            if target + 1e-10 < needed:
                                continue
                            minutes = start + base + delay * ratio
                            remaining = max(0.0, target - draw)
                            money = (
                                spent
                                + tolls * req.toll_per_km
                                + home_used * req.home_price / AC_EFFICIENCY
                            )
                            score = (
                                minutes
                                if policy in ("full", "fixed80")
                                else money + req.vot * minutes
                            )
                            if req.mode == "deadline" and req.deadline is not None:
                                score += max(0, minutes - req.deadline) * 10
                            key = (
                                int(remaining * 20 / cap),
                                stops if limit is not None or group_stops else 0,
                            )
                            if self.distinct_endings and j == n - 1:
                                key = i
                            if key not in candidates or candidates[key].score > score:
                                candidates[key] = Label(
                                    remaining,
                                    max(0.0, stock - energy),
                                    state.home - home_used,
                                    minutes,
                                    money,
                                    stops,
                                    score,
                                    state,
                                    i,
                                    target,
                                    mode,
                                )
            if self.distinct_endings and j == n - 1:
                winners = sorted(candidates.values(), key=lambda x: x.score)
                return [self._plan(label) for label in winners[: self.distinct_endings]]
            # Retain nondominated labels, including an option with the fewest
            # stops when a user cap binds. Dominance is approximate (SOC bins,
            # static driving weights and limited lookahead).
            keep = []
            for item in sorted(candidates.values(), key=lambda x: x.score):
                if any(
                    old.remaining >= item.remaining and old.stops <= item.stops
                    for old in keep
                ):
                    continue
                keep.append(item)
            if len(keep) > 8:
                keep = keep[:6] + [
                    min(keep[6:], key=lambda x: x.stops),
                    max(keep[6:], key=lambda x: x.remaining),
                ]
            if j == n - 1:
                return [self._plan(label) for label in keep[:3]]
            states.append(prepare(j, keep))
        return []


class Corridor(OrderedStops):
    def __init__(
        self,
        network,
        origin,
        path,
        driving,
        sites,
        budget=12.0,
        approaches=None,
        *,
        options=None,
    ):
        self.network = network
        self.driving = driving
        self.req = driving.req
        self.origin = origin
        self.path = path
        self.vertices = network.vertices(origin, path)
        self.prefix = {}
        for mode in MODES:
            summaries = driving.summarize(network.arcs[path], mode)
            self.prefix[mode] = np.vstack([np.zeros(6), summaries.cumsum(axis=0)])
        distance = self.prefix["normal"][:, KM]
        if options is None:
            options = (
                _branches(network, self.vertices, sites, driving, budget)
                if sites and len(path)
                else []
            )
        # Retain short access and high power options every few km. Short packs
        # get a finer grid. This bounds labels on long, dense corridors.
        # A site eliminated by the power/access ranking can still be a
        # good low-detour visit if plugging in is rarely necessary.
        self.nearby = tuple(b.station.node for _, b in options)
        self.options = options
        self.budget = budget
        self.available = len(options)
        self.branches = [Branch(None, 0, 0)]
        spacing = min(12, max(0.5, self.req.capacity / 5))
        buckets = {}
        for _, branch in sorted(options, key=lambda x: x[0]):
            cell = int(distance[branch.enter] / spacing)
            # A replacement may be much nearer by a side street than by
            # following this corridor and doubling back. Keep the directed
            # return onto the corridor, even for a multi-stop continuation.
            if approaches and branch.station.node in approaches:
                for ids in approaches[branch.station.node]:
                    self.branches.append(
                        Branch(
                            branch.station, 0, branch.leave, ids, branch.outbound, True
                        )
                    )
            if buckets.get(cell, 0) >= 2:
                continue
            buckets[cell] = buckets.get(cell, 0) + 1
            self.branches.append(branch)
        self.branches.sort(key=lambda b: (b.leave, b.enter))
        self.branches.append(Branch(None, len(path), len(path)))
        self.predecessors = self._windows()
        self.inbound = {}
        self.outbound = {}
        roads = [
            np.asarray(ids, dtype=np.uint32)
            for b in self.branches
            for ids in (b.inbound, b.outbound)
        ]
        summaries = driving.path_totals(network, roads, MODES)
        for index, b in enumerate(self.branches):
            approach = driving.approach(b.station.meters) if b.station else np.zeros(6)
            for col, mode in enumerate(MODES):
                self.inbound[mode, index] = summaries[2 * index, col] + approach
                self.outbound[mode, index] = summaries[2 * index + 1, col] + approach
        self.potential = [None] + [
            _minutes(self.req.charging(b.station)) for b in self.branches[1:-1]
        ]

    def _windows(self):
        """Bound each incoming leg by its unavoidable corridor energy.

        Branches are sorted by re-entry position. For a fixed next exit,
        moving the re-entry forward can only decrease the corridor energy.
        Discard a predecessor only if even a full pack fails at every speed,
        ignoring both access paths and any deviation reserve.
        """
        leaves = [b.leave for b in self.branches]
        factor = self.driving.factor
        threshold = -(self.req.capacity + 1e-10)
        costs = [self.prefix[mode][:, ENERGY] for mode in MODES]
        starts = [c[leaves].tolist() for c in costs]
        windows = []
        for j, b in enumerate(self.branches):
            stop = bisect_right(leaves, b.enter, hi=1 if b.first_only else j)
            first = stop
            for cost, start in zip(costs, starts, strict=True):
                end = float(cost[b.enter])
                # Match the order of subtraction and scaling in leg_cost
                # and required, including the tolerance for an exact fit.
                first = bisect_left(
                    start, threshold, hi=first, key=lambda x, e=end: (x - e) * factor
                )
                if first == 0:
                    break
            windows.append(range(first, stop))
        return windows

    def leg_cost(self, i, j, mode):
        a, b = self.branches[i], self.branches[j]
        return (
            self.outbound[mode, i]
            + self.prefix[mode][b.enter]
            - self.prefix[mode][a.leave]
            + self.inbound[mode, j]
        )

    def leg_path(self, i, j):
        a, b = self.branches[i], self.branches[j]
        return np.concatenate(
            [
                np.asarray(a.outbound, dtype=np.uint32),
                self.path[a.leave : b.enter],
                np.asarray(b.inbound, dtype=np.uint32),
            ]
        )

    def direct(self, mode):
        return (Leg(None, self.req.battery, mode, self.path, None),)
