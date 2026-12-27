"""Recover an energy-feasible itinerary beyond the candidate road corridors."""

import math
from copy import copy

import numpy as np

from .driving import AC_EFFICIENCY, BASE, DELAY, ENERGY, KM, MODES, TOLLED
from .energy import quantile
from .graph import cost
from .search import Corridor, Leg


def find_witness(network, origin, destination, driving, sites):
    """Solve the energy and stop constraints independently of time or cost.

    At the requested quantile, divide the usable battery by the common
    energy factor. All weights, the starting shortfall and the deviation
    cost are now expressed in nominal kWh. Each charging session can
    reset inventory to capacity. Positive charging power makes full
    departure feasible regardless of arrival inventory.
    """
    if driving.diversion:
        raise ValueError("An active diversion has a separate first-leg allowance")
    req = driving.req
    debt = (req.capacity - req.battery) / driving.factor
    budget = req.capacity / driving.factor - req.deviation_km * driving.deviation_rate
    rate = float(driving.approach(1000)[ENERGY]) / 1000
    return network.energy_path(
        origin,
        destination,
        driving.range_metric(),
        max(0, budget),
        debt,
        {node: site.meters * rate for node, site in sites.items()},
        req.max_stops
        if req.max_stops is not None and req.max_stops < len(sites)
        else None,
    )


def weather_factor(sim, legs):
    """Estimate a common nominal-energy multiplier from a failed path.

    For each weather draw, take the largest demand / nominal ratio over
    legs *before* integrating out the shared consumption multiplier.
    This estimates how much room this path would require. The new path
    can have different conditions, so it always needs a fresh evaluation.
    """
    driving = sim.driving
    worst = np.zeros(sim.req.samples)
    for leg in legs:
        demand, extra = sim.exposure(leg)
        arcs = sim.network.arcs[leg.arcs]
        access = sum(s.meters for s in (leg.station, leg.destination) if s)
        nominal = (
            leg.select(lambda m, arcs=arcs: cost(driving.energy[m], arcs)).sum()
            + driving.approach(access)[ENERGY]
            + extra
        )
        if nominal > 0:
            np.maximum(worst, (demand + extra) / nominal, out=worst)
    return quantile(worst, sim.sigma, sim.req.reach, margin_se=sim.req.reach_margin_se)


def weather_retries(sim, origin, destination, sites, failed, diagnostics):
    """Look for shorter legs without changing the user or scoring model.

    Tightening the nominal budget can require new stations. If the
    initial estimate disconnects the station graph, bisect the interval
    back toward the last connected budget. Limit extra graph sweeps.
    """
    proposal = copy(sim.driving)
    connected = proposal.factor
    upper = math.inf
    suggested = weather_factor(sim, failed)
    for _ in range(3):
        if suggested >= upper:
            suggested = (connected + upper) / 2
        if suggested <= connected + 1e-10:
            return
        proposal.factor = suggested
        result = find_witness(sim.network, origin, destination, proposal, sites)
        diagnostics.append(
            {
                "factor": suggested,
                "status": result.status,
                "settled": result.settled,
                "stops": len(result.stations) if result.status == "ok" else None,
            }
        )
        if result.status != "ok":
            upper = suggested
            continue
        connected = suggested
        plans = witness_plans(sim.network, origin, destination, proposal, sites, result)
        yield plans
        suggested = weather_factor(sim, plans[0])


def _weights(driving):
    """Sample nonnegative weighted sums of energy and road minutes.

    These values, in kWh per minute, cover different marginal trade-offs
    at slow chargers and near a taper. They only propose road paths.
    """
    for price in (0.1, 0.03, 0.008, 0.002):
        weights = driving.range_metric().copy()
        weights[..., :2] += driving.time * price
        yield weights, (price, driving.lower_weights("energy")[1])


def _leg_plans(network, origin, destination, driving, weights, start, original, end):
    """Propose roads and targets for one pair of consecutive stops."""
    req = driving.req
    u = start.node if start else origin
    v = end.node if end else destination
    approach = driving.approach(
        (start.meters if start else 0) + (end.meters if end else 0)
    )
    supply = req.capacity if start else req.battery
    seen = set()

    def choices(path):
        # Score a new path only once, including the driveways at both
        # ends. Retain the minimum-energy profile even if it is slower.
        key = path.tobytes()
        if key in seen:
            return []
        seen.add(key)
        edges = network.arcs[path]
        options = []
        for mode in ("range", *MODES):
            summary = driving.summarize(edges, mode).sum(axis=0) + approach
            kwh = float(summary[ENERGY])
            needed = driving.required(kwh, float(summary[KM]))
            if needed > supply + 1e-8:
                continue
            target = min(req.capacity, needed) if start else req.battery
            minutes = (
                summary[BASE]
                + summary[DELAY] * driving.slowdown[int(req.departure_hour)]
            )
            # The cumulative time to the target is an upper bound on
            # plug time. Inventory carried from earlier charges can
            # reduce it. The simulator will use the actual arriving SOC.
            charge = 0.0
            price = req.home_price / AC_EFFICIENCY
            if start:
                charge = float(req.charging(start).minutes(0, target, req.capacity))
                price = req.public_price / req.efficiency(start)
            money = kwh * price + summary[TOLLED] * req.toll_per_km
            score = money + req.vot * (minutes + charge)
            options.append((minutes, score, Leg(start, target, mode, path, end)))
        return options

    candidates = choices(original)
    if not candidates or candidates[0][2].mode != "range":
        raise ValueError("Range witness violates the leg energy constraint")
    shortest = network.route(u, v, driving.time, bounds=(1, 0))
    if not math.isfinite(shortest.weight):
        raise ValueError("Energy path has no corresponding road path")
    same = np.array_equal(shortest.arcs, original)
    fast = candidates if same else choices(shortest.arcs)
    if not same:
        candidates.extend(fast)
    quick = min(candidates, key=lambda x: x[0])[2]
    # Focus extra road searches on binding legs and high-SOC tapers.
    if not fast or (start and min(x[2].target for x in fast) >= req.capacity * 0.8):
        for table, bounds in weights:
            result = network.route(u, v, table, bounds=bounds)
            if math.isfinite(result.weight):
                candidates.extend(choices(result.arcs))
    balanced = min(candidates, key=lambda x: x[1])[2]
    return candidates[0][2], quick, balanced


def witness_plans(network, origin, destination, driving, sites, witness):
    """Retain the minimum-stop witness and try faster feasible alternatives.

    Minimum-stop paths can require both slow side streets and repeated
    charges to nearly 100%. Re-open a corridor along a feasible path to
    discover intermediate chargers. The new, shorter legs may permit a
    return to faster roads. Every plan still passes the full simulation.
    """
    if witness.status != "ok":
        return []
    req = driving.req
    driving.range_metric()
    stations = [None, *(sites[node] for node in witness.stations), None]
    weights = tuple(_weights(driving))

    def improve(segments):
        by_leg = (
            _leg_plans(network, origin, destination, driving, weights, start, ids, end)
            for start, ids, end in segments
        )
        return tuple(zip(*by_leg, strict=True))

    efficient, fast, balanced = improve(
        zip(stations[:-1], witness.legs, stations[1:], strict=True)
    )
    proposals = [efficient, fast, balanced]
    if not witness.stations or req.max_stops == len(witness.stations):
        return proposals
    previous = None
    for _ in range(2):
        path = np.concatenate([leg.arcs for leg in balanced])
        if previous is not None and np.array_equal(previous, path):
            break
        previous = path
        corridor = Corridor(network, origin, path, driving, sites)
        options = corridor.solve()
        if not options:
            break
        proposals.extend(options)
        _, fast, balanced = improve(
            (leg.station, leg.arcs, leg.destination) for leg in options[0]
        )
        proposals.extend([fast, balanced])
    return proposals
