"""Refine cruising policy on a fixed sequence of directed road links."""

from dataclasses import replace

import numpy as np

from .driving import AC_EFFICIENCY, BASE, ENERGY, MODES
from .graph import ASSUMED


def speed_effect(leg, driving, arcs, targets):
    """Compare nominal motion on precisely these links with normal cruising.

    Queue draws, battery inventory and shifted arrival times at later links
    are deliberately excluded. All policies have the same station access.
    """
    km = arcs["dm"] * 0.0001
    reduction = arcs["speed"].astype(float) - targets
    if np.any(reduction < -1e-10):
        raise ValueError("A cruise target exceeds a road speed ceiling")
    reduced = reduction > 1e-10
    delta = np.zeros(2)
    if reduced.any():
        normal = driving.summarize(arcs, "normal")
        selected = leg.select(lambda mode: driving.summarize(arcs, mode))
        delta = (selected - normal)[:, [BASE, ENERGY]].sum(axis=0)
    return {
        "road_km": float(km.sum()),
        "reduced_km": float(km[reduced].sum()),
        "reduced_on_assumed_km": float(
            km[reduced & ((arcs["flags"] & ASSUMED) != 0)].sum()
        ),
        "extra_base_minutes": float(delta[0]),
        "saved_kwh": float(-delta[1]),
    }


def upgrades(minutes, energy):
    """Trace the supported time/energy choices from least energy to fastest.

    Each column is one road link. Rows go from normal to steady to eco
    speed, so travel time cannot decrease. Energy need not be monotone.
    Keep the middle point only when it lies below the line through both
    extremes. Each remaining upgrade spends positive kWh to save minutes.
    """
    fastest, steady, eco = energy
    direct = energy.argmin(axis=0).astype(np.uint8)
    # Choose the faster policy when energy costs tie. Split an upgrade
    # only when its two slopes strictly decrease in order of application.
    t0, t1, t2 = minutes
    split = (
        (direct == 2)
        & (steady < fastest)
        & ((t2 - t1) * (fastest - steady) > (t1 - t0) * (steady - eco))
    )
    active = np.flatnonzero(direct)
    extra = np.flatnonzero(split)
    link = np.r_[active, extra]
    source = np.r_[direct[active], np.ones(len(extra), dtype=np.uint8)]
    target = np.r_[split[active].astype(np.uint8), np.zeros(len(extra), dtype=np.uint8)]
    kwh = energy[target, link] - energy[source, link]
    saved = minutes[source, link] - minutes[target, link]
    order = np.argsort(-saved / kwh, kind="stable")
    return direct, link[order], target[order], kwh[order], saved[order]


def profile(leg, minutes, initial, link, target, count, charge):
    """Materialize a prefix. A link can have two successive upgrades."""
    chosen = initial.copy()
    # Speeds are ordered fastest first. minimum.at applies both updates
    # to the same link even when their indices repeat.
    np.minimum.at(chosen, link[:count], target[:count])
    times = minutes[chosen, np.arange(len(chosen))]
    for m, mode in enumerate(MODES):
        if np.array_equal(times, minutes[m]):
            return replace(leg, mode=mode, target=charge, cruise=b"")
    return replace(leg, mode="adaptive", target=charge, cruise=chosen.tobytes())


def leg_options(network, driving, leg, step):
    """Try faster travel at the current charge and a new joint charge/speed."""
    if not len(leg.arcs):
        return leg, leg
    req = driving.req
    arcs = network.arcs[leg.arcs]
    data = np.stack([driving.summarize(arcs, mode) for mode in MODES])
    minutes, energy = data[:, :, BASE], data[:, :, ENERGY]
    initial, link, target, increments, saved = upgrades(minutes, energy)
    if not len(link):
        return leg, leg
    site = leg.station
    access = sum(s.meters for s in (site, leg.destination) if s)
    minimum = float(energy.min(axis=0).sum() + driving.approach(access)[ENERGY])
    use = minimum + np.r_[0.0, increments.cumsum()]
    required = driving.required(use, step["km"], first=site is None)
    capacity = req.capacity if site else req.battery
    end = int(np.searchsorted(required, capacity + 1e-10, side="right"))
    if not end:
        return leg, leg
    fixed = int(np.searchsorted(required, leg.target + 1e-10, side="right"))
    quick = (
        profile(leg, minutes, initial, link, target, fixed - 1, leg.target)
        if fixed
        else leg
    )
    # Screen every attainable prefix at the corresponding minimum target.
    # Queue and purchase costs use expected arrival energy here. Final
    # scoring restores conditional charges and traffic under all draws.
    gains = np.r_[0.0, saved.cumsum()][:end]
    charge = np.minimum(capacity, required[:end])
    if site:
        arrival = step["station"]["arrival_kwh"]
        departure = np.maximum(arrival, charge)
        bought = departure - arrival
        plug = req.charging(site).minutes(arrival, departure, req.capacity)
        penalty = req.session_fee + req.vot * (req.queue + req.connect)
        costs = (
            bought * req.public_price / req.efficiency(site)
            + penalty * (bought > 1e-8)
            + req.vot * plug
        )
    else:
        costs = use[:end] * req.home_price / AC_EFFICIENCY
    best = int(np.argmin(costs - req.vot * gains))
    amount = float(charge[best]) if site else req.battery
    balanced = profile(leg, minutes, initial, link, target, best, amount)
    return quick, balanced


def refine_speeds(network, driving, evaluation):
    options = [
        leg_options(network, driving, leg, step)
        for leg, step in zip(evaluation.legs, evaluation["legs"], strict=True)
    ]
    yield from zip(*options, strict=True)
