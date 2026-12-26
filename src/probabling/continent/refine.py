"""Refine partial charges for the best station sequences from the label search."""

from dataclasses import replace

import numpy as np
from scipy.special import ndtri

from ..charging import EFFICIENCY
from .driving import ENERGY
from .graph import cost


def refine_targets(evaluation, driving, *, network=None, between=None):
    """Shift charge between consecutive stops with different acceptance rates.

    For fixed roads and speeds, compare buying now versus buying at the next
    stop. Screen at 1% intervals using 32 equally weighted consumption quantiles.
    No driving time is saved at this stage and later carry is approximate. The
    planner retains the original plan and tests this proposal with all scenarios.
    The optional between profile only changes legs between pairs of chargers.
    This leaves the fixed initial inventory and the final leg unchanged.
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
        kwh = step["kwh"]
        if between is not None and leg.destination and leg.mode != between:
            edges = network.arcs[leg.arcs]
            new = float(cost(driving.energy[between], edges).sum())
            new += float(driving.approach(leg.station.meters)[ENERGY])
            new += float(driving.approach(leg.destination.meters)[ENERGY])
            if driving.required(new, step["km"]) <= cap:
                kwh = new
                leg = replace(leg, mode=between)
        required = driving.required(kwh, step["km"])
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
        arrival = np.maximum(0, depart - kwh * draw)
        onward = legs[i + 1]
        _, later = visit(arrival, onward.target, onward.station)
        best = np.argmin((here + later).mean(axis=1))
        inventory = arrival[best]
        legs[i] = replace(leg, target=float(levels[best]))
    return tuple(legs)


def adjacent_targets(evaluation, driving):
    """Probe the neighboring SOC values around the largest discretionary fill.

    The pair approximation ignores the effect on downstream stop times and
    queues. Re-evaluating these two trials with the full simulator corrects
    for some of the error without enumerating every combination of targets.
    """
    cap = driving.req.capacity
    legs = evaluation.legs
    candidates = []
    for i, leg in enumerate(legs[1:-1], 1):
        step = evaluation["legs"][i]
        needed = driving.required(step["kwh"], step["km"])
        if leg.target > needed + 1e-8:
            candidates.append((leg.target - needed, i, needed))
    if not candidates:
        return
    _, i, floor = max(candidates)
    for delta in (-0.01 * cap, 0.01 * cap):
        amount = max(floor, min(cap, legs[i].target + delta))
        if abs(amount - legs[i].target) > 1e-8:
            yield legs[:i] + (replace(legs[i], target=amount),) + legs[i + 1 :]
