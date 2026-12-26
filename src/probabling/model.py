"""Small synthetic EV and delay priors for the Leipzig experiment."""

import math
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np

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

    def __post_init__(self):
        if not 0 <= self.battery <= 60 or not 0 <= self.vot < math.inf:
            raise ValueError("Expected 0–60 kWh and finite nonnegative VOT")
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
    stop: int | None = None  # number of traversed segments before charging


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


def reliability(available, mean):
    if not mean:
        return 1.0
    if not available:
        return 0.0
    return NORMAL.cdf((math.log(available / mean) + SIGMA**2 / 2) / SIGMA)


class Scenarios:
    def __init__(self, seed, n=4096):
        rng = np.random.default_rng(seed)
        self.traffic = rng.lognormal(-(0.4**2) / 2, 0.4, n)
        self.corridors = rng.lognormal(-(0.55**2) / 2, 0.55, (32, n))
        self.queues = rng.exponential(2, (4, n))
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
        before = sum(v[2] for v in values[: plan.stop])
        # One shared lognormal consumption multiplier. Charge a fixed amount
        # so both prefix and total consumption fit the same quantile.
        factor = math.exp(SIGMA * NORMAL.inv_cdf(req.reach) - SIGMA**2 / 2)
        charge = 0.0
        pause = 0.0
        if plan.stop is not None:
            charge = max(0, math.ceil((mean * factor - req.battery) * 100) / 100)
            if charge:
                station = net.stations.index(legs[plan.stop - 1].end)
                pause = 3 + charge * 60 / 50 + self.queues[station]
        reach = min(
            reliability(req.battery, before), reliability(req.battery + charge, mean)
        )
        total = driving + pause
        # €0.32/kWh consumed, €0.18/kWh public charging premium, €1 session.
        cost = 0.32 * mean + 0.18 * charge + float(charge > 0)
        expected = float(total.mean())
        generalized = cost + req.vot * expected
        score = generalized
        if req.mode == "averse":
            score += 0.5 * float(np.std(req.vot * total + 0.32 * mean * self.energy))
        # Energy and traffic are independent under this prior.
        ontime = (
            None
            if req.deadline is None
            else reach * float(np.mean(total <= req.deadline))
        )
        status = "ok"
        if reach < req.reach or req.battery + charge > 60:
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
        )
