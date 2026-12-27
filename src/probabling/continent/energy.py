"""Joint battery reachability conditional on spatially varying road demand."""

import math
from dataclasses import dataclass

import numpy as np
from scipy.optimize import brentq
from scipy.special import ndtr, ndtri


def moments(demand, sigma):
    """Mean and SD of D × X, where log X is N(−σ²/2, σ²), independent of D."""
    mean = float(np.mean(demand))
    var = float(np.var(demand))
    return mean, math.sqrt(var + (mean * mean + var) * math.expm1(sigma**2))


def limit(target, demand):
    """Largest residual multiplier that the given inventory can cover."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(demand > 0, np.divide(target, demand), np.inf)


def cdf(cutoff, sigma):
    """Conditional survival probability of an energy budget in each scenario."""
    with np.errstate(divide="ignore"):
        return ndtr((np.log(cutoff) + 0.5 * sigma**2) / sigma)


def probability(cutoff, sigma):
    return float(np.mean(cdf(cutoff, sigma)))


def standard_error(values):
    """Monte Carlo SE across independent conditions, separate from trip SD."""
    return (
        float(np.std(values, ddof=1) / math.sqrt(len(values)))
        if len(values) > 1
        else None
    )


def screened_reach(values, margin_se):
    """Apply a numerical margin to the model estimate, without changing its SD."""
    mean = float(np.mean(values))
    if not margin_se:
        return mean
    error = standard_error(values)
    if error is None:
        raise ValueError("A sampling margin requires at least two draws")
    return max(0.0, mean - margin_se * error)


def quantile(demand, sigma, q, *, margin_se=0.0):
    """Threshold for a mixture of conditional means times a shared residual."""
    upper = float(np.max(demand)) * math.exp(sigma * ndtri(q) - 0.5 * sigma**2)
    if upper == 0:
        return 0.0

    def residual(kwh):
        return screened_reach(cdf(limit(kwh, demand), sigma), margin_se) - q

    if residual(0) >= 0:
        return 0.0
    if margin_se:
        # A sampling margin can push the root above the largest
        # conditional quantile. The screen tends to one as supply grows.
        while residual(upper) < 0:
            upper *= 2
    if residual(upper) <= 0:
        return upper
    return brentq(residual, 0, upper, xtol=1e-10)


def leg_budget(demand, extra, floor, sigma, q):
    """Compare a departure floor and a marginal quantile in the same SD units.

    Both include the unused diversion allowance. The shared multiplier
    applies to demand and allowance together. The driver may have surplus
    from an earlier charge, so this is not the conditional reach calculation.
    """
    exposure = demand + extra
    mean, sd = moments(exposure, sigma)
    needed = quantile(exposure, sigma, q)
    return {
        "mean_kwh": mean,
        "sd_kwh": sd,
        "allowance_mean_kwh": extra,
        "floor_margin_sd": (floor - mean) / sd if sd else None,
        "standalone_required_kwh": needed,
        "standalone_required_sd": (needed - mean) / sd if sd else None,
    }


def conditional_se(prefix, current):
    """Delta-method SE of a conditional reach estimate on paired draws."""
    denominator = float(np.mean(prefix))
    if not denominator:
        return None
    conditional = float(np.mean(current)) / denominator
    se = standard_error(current - conditional * prefix)
    return se / denominator if se is not None else None


@dataclass(frozen=True)
class Inventory:
    """For each past departure, retain its floor and demand since then.

    All bounds apply pointwise to each weather scenario. The shared
    residual X can be integrated out exactly even when inventory carries
    through several visits. 'arrival' excludes the diversion allowance,
    'safe' requires that allowance at every arrival along the way.
    """

    stocks: tuple = ()
    arrival: float | np.ndarray = math.inf
    safe: float | np.ndarray = math.inf
    leg: float | np.ndarray = math.inf

    def advance(self, target, demand, extra=0.0):
        # A newer floor of at least the same size dominates the old one
        # for every nonnegative draw. Drop these terms on long itineraries.
        stocks = tuple(
            (kwh, used + demand) for kwh, used in self.stocks if kwh > target
        ) + ((target, demand),)

        def bound(reserve):
            return np.maximum.reduce(
                [limit(kwh, used + reserve) for kwh, used in stocks]
            )

        arrival = bound(0)
        safe = bound(extra) if extra else arrival
        return Inventory(
            stocks,
            np.minimum(self.arrival, arrival),
            np.minimum(self.safe, safe),
            safe,
        )


def joint_floors(exposures, targets, capacity, sigma, q, *, margin_se=0.0):
    """Raise proposed station targets by a common margin in SD units.

    The first departure is fixed. For this screening step every target
    must cover its own leg, regardless of earlier surplus. The final replay
    still carries surplus through every subsequent session. Full batteries
    reset the inventory, so no fill policy can repair a failed upper bound.
    """
    if len(exposures) <= 1:
        return targets
    initial = limit(targets[0], exposures[0])
    rows = [
        (demand, proposed, *moments(demand, sigma))
        for demand, proposed in zip(exposures[1:], targets[1:], strict=True)
    ]

    def levels(z):
        return [
            targets[0],
            *(min(capacity, max(floor, mu + z * sd)) for _, floor, mu, sd in rows),
        ]

    def residual(amounts):
        cutoff = initial
        for amount, (demand, *_) in zip(amounts[1:], rows, strict=True):
            cutoff = np.minimum(cutoff, limit(amount, demand))
        return screened_reach(cdf(cutoff, sigma), margin_se) - q

    if residual(targets) >= -1e-12:
        return targets
    upper = [targets[0], *([capacity] * len(rows))]
    if residual(upper) < -1e-12:
        return targets
    # Finite search interval also in nearly deterministic scenarios. A
    # zero-demand leg cannot be binding. Bracket by expanding as needed.
    low, high = -1.0, 1.0
    while residual(levels(low)) > 0:
        low *= 2
    while residual(levels(high)) < 0:
        if high >= 1e4:
            return upper
        high *= 2
    z = brentq(lambda x: residual(levels(x)), low, high, xtol=1e-10)
    return levels(z + 1e-9)
