"""Experimental fixed-itinerary descent. Always rescore with Simulation."""

from dataclasses import replace
from math import exp, log, pi, sqrt

import numpy as np
from scipy.special import ndtr, ndtri

from .driving import Driving


def activation(levels, cumulative, i, req):
    """Plug if every prior target minus intervening demand is below target i.

    Return probability, binding prior and derivative w.r.t. target i.
    The prior receives the opposite derivative. At ties pick one branch.
    """
    threshold, owner, distance = 0.0, 0, 0.0
    for j in range(i):
        demand = cumulative[i] - cumulative[j]
        difference = levels[j] - levels[i] + 1e-8
        if demand == 0:
            if difference >= 0:
                return 0.0, j, 0.0
        elif difference > threshold * demand:
            threshold, owner, distance = difference / demand, j, demand
    if threshold == 0:
        return 1.0, owner, 0.0
    sigma = req.energy_sigma
    z = (log(threshold) + sigma**2 / 2) / sigma
    probability = 1 - ndtr(z) / req.reach
    if probability <= 0:
        return 0.0, owner, 0.0
    density = exp(-z * z / 2) / (sqrt(2 * pi) * sigma * threshold)
    return probability, owner, density / (req.reach * distance)


class Targets:
    """Prices and mean charging time conditional on the requested energy quantile."""

    def __init__(self, req, plan):
        if plan["status"] != "ok" or len(plan.legs) < 3:
            raise ValueError("Expected a feasible plan with at least two visits")
        self.req = req
        self.legs = plan.legs
        self.initial = np.array([leg.target for leg in self.legs], dtype=float)
        self.demand = np.array([step["kwh"] for step in plan["legs"]])
        self.cumulative = np.r_[0.0, self.demand.cumsum()]
        driving = Driving(req)
        self.low = np.array(
            [
                req.battery,
                *(
                    driving.required(step["kwh"], step["km"])
                    for step in plan["legs"][1:]
                ),
            ]
        )
        if np.any(self.low > req.capacity + 1e-8):
            raise ValueError("Required energy exceeds capacity")
        self.low = np.minimum(self.low, req.capacity)
        self.high = np.full_like(self.low, req.capacity)
        self.high[[0, -1]] = self.low[[0, -1]]
        sigma = req.energy_sigma
        self.draws = np.exp(
            sigma * ndtri(req.reach * (np.arange(64) + 0.5) / 64) - sigma**2 / 2
        )

    def cost(self, levels):
        req = self.req
        gradient = np.zeros_like(levels, dtype=float)
        inventory = np.full_like(self.draws, req.battery)
        owner = np.zeros(len(inventory), dtype=int)
        overhead = req.session_fee + req.vot * (req.connect + req.queue)
        value = 0.0
        for i, leg in enumerate(self.legs[1:], 1):
            inventory = np.maximum(0.0, inventory - self.draws * self.demand[i - 1])
            target = levels[i]
            station = leg.station
            curve = req.charging(station)
            price = req.public_price / req.efficiency(station)
            plugs = inventory < target
            arrival = inventory[plugs]
            minutes = curve.minutes(arrival, target, req.capacity)
            value += np.sum(price * (target - arrival) + req.vot * minutes) / len(
                inventory
            )

            # Each scenario carries the derivative of its last active target.
            def marginal(kwh, price=price, curve=curve):
                return price + req.vot * curve.minutes_per_kwh(kwh / req.capacity)

            gradient[i] += plugs.mean() * marginal(target)
            gradient -= np.bincount(
                owner[plugs], weights=marginal(arrival), minlength=len(levels)
            ) / len(inventory)
            inventory[plugs] = target
            owner[plugs] = i
            probability, prior, rate = activation(levels, self.cumulative, i, req)
            value += overhead * probability
            gradient[i] += overhead * rate
            gradient[prior] -= overhead * rate
        gradient[0] = 0
        return float(value), gradient

    def solve(self):
        """Projected descent with Armijo backtracking, in battery kWh."""
        x = np.clip(self.initial, self.low, self.high)
        value, g = self.cost(x)
        step = 1.0
        for _ in range(40):
            for _ in range(20):
                trial = np.clip(x - step * g, self.low, self.high)
                delta = trial - x
                if np.max(np.abs(delta)) < 1e-6:
                    return x
                score, grad = self.cost(trial)
                if score <= value + 1e-4 * (g @ delta):
                    x, value, g = trial, score, grad
                    step = min(100.0, step * 2)
                    break
                step *= 0.5
            else:
                break
        return x

    def proposal(self, levels, *, rounded=False):
        if rounded:
            unit = self.req.capacity / 100
            levels = np.rint(levels / unit) * unit
        return tuple(
            replace(leg, target=float(level))
            for leg, level in zip(
                self.legs, np.clip(levels, self.low, self.high), strict=True
            )
        )
