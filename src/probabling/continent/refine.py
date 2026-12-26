"""Refine partial charges for the best station sequences from the label search."""

from dataclasses import replace

import numpy as np
from scipy.special import ndtri

from ..charging import EFFICIENCY


def refine_targets(evaluation, driving):
    """Shift charge between consecutive stops with different acceptance rates.

    For fixed roads and speeds, compare buying now versus buying at the next
    stop. Screen at 1% intervals using 32 equally weighted consumption quantiles.
    No driving time is saved at this stage and later carry is approximate. The
    planner retains the original plan and tests this proposal with all scenarios.
    """
    req = driving.req
    legs = list(evaluation.legs)
    if len(legs) < 3:
        return evaluation.legs
    q = (np.arange(32) + 0.5) * (evaluation["arrival_probability"] / 32)
    draw = np.exp(req.energy_sigma * ndtri(q) - req.energy_sigma**2 / 2)
    cap = req.capacity
    inventory = np.full(draw.shape, req.battery, dtype=float)
    grid = cap * np.linspace(0, 1, 101)
    unit = req.public_price / EFFICIENCY
    overhead = req.session_fee + req.vot * (req.queue + req.connect)

    def visit(arrival, target, station):
        end = np.maximum(arrival, target)
        bought = end - arrival
        delay = req.charging(station).minutes(arrival, end, cap)
        cost = bought * unit + (bought > 1e-8) * overhead + req.vot * delay
        return end, cost

    for i, (leg, step) in enumerate(zip(legs, evaluation["legs"], strict=True)):
        if not i:
            inventory = np.maximum(0, inventory - step["kwh"] * draw)
            continue
        required = driving.required(step["kwh"], step["km"])
        if required > cap + 1e-10:
            return evaluation.legs
        floor = min(cap, required)
        if i == len(legs) - 1:
            # There is no subsequent purchase to displace by buying extra.
            legs[i] = replace(leg, target=floor)
            break
        levels = np.unique(np.r_[floor, leg.target, grid[grid >= floor]])
        levels = levels[levels >= floor - 1e-10]
        depart, here = visit(inventory, levels[:, None], leg.station)
        arrival = np.maximum(0, depart - step["kwh"] * draw)
        onward = legs[i + 1]
        _, later = visit(arrival, onward.target, onward.station)
        best = np.argmin((here + later).mean(axis=1))
        inventory = arrival[best]
        legs[i] = replace(leg, target=float(levels[best]))
    return tuple(legs)
