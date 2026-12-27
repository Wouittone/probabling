"""Joint charging proposals for fixed roads and a fixed sequence of visits.

A layer contains all allowed departure targets and cruise choices on one
leg. On arrival, use the *previous target* less sampled road consumption.
With a target floor, surplus from earlier visits can only raise the true
arrival inventory. This surrogate can overprice a session. The full
simulator always carries surplus through every subsequent leg.
"""

from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
from scipy.special import ndtri

from .driving import BASE, DELAY, ENERGY, KM, MODES, TOLLED
from .search import Leg


@dataclass(frozen=True)
class Layer:
    choices: tuple[Leg, ...]
    mode: np.ndarray
    target: np.ndarray
    demand: np.ndarray
    road_price: np.ndarray

    def leg(self, index):
        return replace(self.choices[self.mode[index]], target=float(self.target[index]))


def options(network, driving, leg, grid):
    """Include the original speed policy, even if it varies by road link."""
    req = driving.req
    arcs = network.arcs[leg.arcs]
    distance = sum(s.meters for s in (leg.station, leg.destination) if s)
    access = driving.approach(distance)
    choices = [leg]
    choices.extend(replace(leg, mode=m, cruise=b"") for m in MODES if leg.mode != m)
    seen = set()
    rows = []
    for i, choice in enumerate(choices):
        row = choice.select(lambda m: driving.summarize(arcs, m)).sum(axis=0) + access
        if row.tobytes() in seen:
            continue
        seen.add(row.tobytes())
        need = driving.required(row[ENERGY], row[KM], first=leg.station is None)
        ceiling = req.battery if leg.station is None else req.capacity
        if need > ceiling + 1e-10:
            continue
        need = min(need, ceiling)
        if leg.station is None:
            targets = np.array([req.battery])
        elif leg.destination is None:
            # There is no later charging station where a larger fill can save money.
            targets = np.array([need])
        else:
            targets = np.unique(np.r_[need, leg.target, grid])
            targets = targets[targets >= need]
        minutes = row[BASE] + row[DELAY] * driving.slowdown[int(req.departure_hour)]
        price = req.vot * minutes + req.toll_per_km * row[TOLLED]
        rows.append((i, targets, row[ENERGY], price))
    if not rows:
        return None
    repeats = [len(t) for _, t, _, _ in rows]
    return Layer(
        tuple(choices),
        np.repeat([i for i, *_ in rows], repeats),
        np.concatenate([t for _, t, _, _ in rows]),
        np.repeat([e for _, _, e, _ in rows], repeats),
        np.repeat([p for *_, p in rows], repeats),
    )


def session_prices(req, station, arrivals, targets):
    """Expected cost for every previous choice and every next charge target.

    Arrival rows are sorted from lowest to highest inventory. Prefix sums
    avoid constructing a previous × next × scenario array. Treat queue and
    setup as a fixed cost only where the simulation would actually plug in.
    """
    cap = req.capacity
    curve = req.charging(station)
    unit = req.public_price / req.efficiency(station)
    overhead = req.session_fee + req.vot * (req.queue + req.connect)

    def value(kwh):
        return unit * kwh + req.vot * cap * curve.cumulative(kwh / cap)

    n = arrivals.shape[1]
    prefix = np.zeros((len(arrivals), n + 1))
    np.cumsum(value(arrivals), axis=1, out=prefix[:, 1:])
    cuts = np.stack([np.searchsorted(row, targets) for row in arrivals])
    paid = np.stack([np.searchsorted(row, targets - 1e-8) for row in arrivals])
    difference = cuts * value(targets) - np.take_along_axis(prefix, cuts, axis=1)
    return (np.maximum(difference, 0) + overhead * paid) / n


def solve(req, layers, draws):
    """Minimize the finite, static surrogate exactly by forward dynamic programming."""
    prices = layers[0].road_price
    parents = []
    for earlier, current in pairwise(layers):
        arrivals = np.maximum(
            0, earlier.target[:, None] - earlier.demand[:, None] * draws[::-1]
        )
        # Different speeds have many of the same departure targets.
        levels, inverse = np.unique(current.target, return_inverse=True)
        station = current.choices[0].station
        transitions = session_prices(req, station, arrivals, levels)
        transitions += prices[:, None]
        best = np.argmin(transitions, axis=0)
        parents.append(best[inverse])
        prices = current.road_price + transitions[best, np.arange(len(levels))][inverse]
    winner = np.argmin(prices)
    path = [winner]
    for indices in reversed(parents):
        path.append(indices[path[-1]])
    legs = tuple(layer.leg(i) for layer, i in zip(layers, reversed(path), strict=True))
    return legs, float(prices[winner])


def joint_targets(network, driving, legs):
    """Propose targets and speeds to re-evaluate under the full stochastic model."""
    req = driving.req
    grid = req.capacity * np.arange(req.charge_step, 100, req.charge_step) / 100
    grid = np.r_[grid, req.capacity]
    layers = []
    for leg in legs:
        layer = options(network, driving, leg, grid)
        if layer is None:
            # The original may depend on charge carried from more than one visit ago.
            return legs
        layers.append(layer)
    q = req.reach * (np.arange(32) + 0.5) / 32
    draws = np.exp(req.energy_sigma * ndtri(q) - req.energy_sigma**2 / 2)
    result, _ = solve(req, layers, draws)
    return result
