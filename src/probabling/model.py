"""Small synthetic EV and delay priors for the Leipzig experiment."""

import math
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np

from .charging import CURVES

NORMAL = NormalDist()
SIGMA = 0.08
PROFILES = ("normal", "eco")


@dataclass(frozen=True)
class Request:
    battery: float = 3.0
    vot: float = 0.80
    mode: str = "neutral"
    deadline: float | None = None
    confidence: float = 0.95
    reach: float = 0.999
    seed: int = 42
    max_stops: int | None = None
    capacity: float = 60.0
    curve: str = "id4"
    charger_kw: float = 50.0

    def __post_init__(self):
        if self.curve not in CURVES or not 0 < self.charger_kw < math.inf:
            raise ValueError("Invalid curve or station power")
        if self.max_stops is not None and (
            type(self.max_stops) is not int or self.max_stops < 0
        ):
            raise ValueError("Maximum charging stops must be a nonnegative integer")
        if not 0 < self.capacity < math.inf or not 0 <= self.battery <= self.capacity:
            raise ValueError(
                "Usable battery must be between zero and the positive capacity"
            )
        if not 0 <= self.vot < math.inf:
            raise ValueError("Expected finite nonnegative VOT")
        if self.mode not in ("neutral", "averse", "deadline") or (
            self.mode == "deadline" and self.deadline is None
        ):
            raise ValueError("Choose neutral, averse or deadline with a time budget")
        if self.deadline is not None and not 0 <= self.deadline < math.inf:
            raise ValueError("Invalid deadline in minutes")
        if not 0 < self.confidence <= 1 or not 0 < self.reach < 1 or self.seed < 0:
            raise ValueError("Invalid probability or seed")


@dataclass(frozen=True)
class Plan:
    path: tuple[int, ...]
    profile: str
    stops: tuple[int, ...] = ()  # segment offsets in travel order


@dataclass(frozen=True)
class Session:
    offset: int
    node: int
    charge: float
    minutes: float


@dataclass
class Result:
    plan: Plan
    km: float
    kwh: float
    charge: float
    drive: float
    pause: float
    minutes: float
    p50: float
    p95: float
    on_time: float | None
    reach: float
    euros: float
    generalized: float
    score: float
    status: str
    sessions: tuple[Session, ...]


def segment(edge, profile):
    speed = (
        edge.limit
        if profile == "normal"
        else min(edge.limit, max(30, 0.78 * edge.limit))
    )
    free = 60 * edge.km / speed
    # Synthetic expected congestion and junction delay in minutes.
    fraction = {
        "motorway": 0.08,
        "trunk": 0.18,
        "primary": 0.32,
        "secondary": 0.27,
    }.get(edge.road, 0.20)
    delay = 60 * edge.km / edge.limit * fraction + 0.035
    kwh = edge.km * (0.112 + 0.000011 * speed**2) + 0.012 * (free + delay)
    return free, delay, kwh


def reliability(available, mean, sigma=SIGMA):
    if not mean:
        return 1.0
    if not available:
        return 0.0
    return NORMAL.cdf((math.log(available / mean) + sigma**2 / 2) / sigma)


def energy_factor(req, sigma=SIGMA):
    return math.exp(sigma * NORMAL.inv_cdf(req.reach) - sigma**2 / 2)


class Scenarios:
    def __init__(self, seed, n=4096):
        rng = np.random.default_rng(seed)
        self.traffic = rng.lognormal(-(0.4**2) / 2, 0.4, n)
        self.corridors = rng.lognormal(-(0.55**2) / 2, 0.55, (32, n))
        self.seed = seed
        self.queues = {}
        self.energy = rng.lognormal(-(SIGMA**2) / 2, SIGMA, n)

    def evaluate(self, net, plan, req):
        legs = [net.edges[i] for i in plan.path]
        values = [segment(e, plan.profile) for e in legs]
        delays = np.zeros(32)
        for e, (_, delay, _) in zip(legs, values, strict=True):
            # Nearby segments share a synthetic congestion factor.
            lat, lon = e.shape[0]
            bucket = (int((lat - 51.295) * 40) * 8 + int((lon - 12.27) * 36)) % 32
            delays[bucket] += delay
        driving = sum(v[0] for v in values) + self.traffic * (delays @ self.corridors)
        mean = sum(v[2] for v in values)
        # At the requested quantile, buy only what the next leg needs.
        # For lower consumption draws a purchase can be clipped by capacity.
        # Every possible last full battery yields an upper bound on inventory:
        # initial energy (or capacity) + purchases - consumption since then.
        factor = energy_factor(req)
        bounds = [(req.battery, 0.0)]
        reach = 1.0
        successful = np.ones_like(driving, dtype=bool)
        sessions = []
        pause = np.zeros_like(driving)
        inventory = np.full_like(driving, req.battery)
        purchased = np.zeros_like(driving)
        previous = 0
        if any(not 0 < offset < len(legs) for offset in plan.stops):
            raise ValueError("Charging stops must be inside the path")
        for offset in (*plan.stops, len(legs)):
            if previous and offset <= previous:
                raise ValueError("Charging offsets must increase within the path")
            demand = sum(v[2] for v in values[previous:offset])
            if previous:
                node = legs[previous - 1].end
                if node not in net.stations:
                    raise ValueError("Charging requires a station")
                remaining = min(a - factor * b for a, b in bounds)
                needed = min(req.capacity, demand * factor) - max(0, remaining)
                amount = min(
                    req.capacity - max(0, remaining), math.ceil(needed * 100) / 100
                )
                if amount > 0:
                    bounds = [(a + amount, b) for a, b in bounds]
                    bounds.append((req.capacity, 0.0))
                    actual = np.minimum(amount, req.capacity - inventory)
                    power = CURVES[req.curve].at(req.charger_kw)
                    charging = power.minutes(
                        inventory, inventory + actual, req.capacity
                    )
                    inventory += actual
                    purchased += actual
                    if node not in self.queues:
                        rng = np.random.default_rng([self.seed, node, 1])
                        self.queues[node] = rng.exponential(2, len(driving))
                    duration = 3 + charging + self.queues[node]
                    pause += duration
                    sessions.append(
                        Session(previous, node, amount, float(duration.mean()))
                    )
            bounds = [(a, b + demand) for a, b in bounds]
            reach = min(reach, *(reliability(a, b) for a, b in bounds))
            successful &= inventory >= self.energy * demand
            inventory = np.maximum(0, inventory - self.energy * demand)
            previous = offset
        charge = sum(s.charge for s in sessions)
        plan = Plan(plan.path, plan.profile, tuple(s.offset for s in sessions))
        total = driving + pause
        # €0.32/kWh consumed, €0.18/kWh public charging premium, €1 session.
        cost = 0.32 * mean + 0.18 * float(purchased.mean()) + len(sessions)
        expected = float(total.mean())
        generalized = cost + req.vot * expected
        score = generalized
        if req.mode == "averse":
            score += 0.5 * float(
                np.std(req.vot * total + 0.32 * mean * self.energy + 0.18 * purchased)
            )
        # Capacity clipping couples charging time to energy. Estimate the
        # conditional arrival fraction among successful consumption draws.
        ontime = (
            None
            if req.deadline is None
            else reach * float(np.mean(total[successful] <= req.deadline))
            if successful.any()
            else 0.0
        )
        status = "ok"
        if req.max_stops is not None and len(sessions) > req.max_stops:
            status = "stops"
        elif reach < req.reach:
            status = "range"
        elif req.mode == "deadline" and ontime < req.confidence:
            status = "late"
        p50, p95 = np.percentile(total, [50, 95])
        return Result(
            plan,
            sum(e.km for e in legs),
            mean,
            charge,
            float(driving.mean()),
            float(np.mean(pause)),
            expected,
            float(p50),
            float(p95),
            ontime,
            reach,
            cost,
            generalized,
            score,
            status,
            tuple(sessions),
        )
