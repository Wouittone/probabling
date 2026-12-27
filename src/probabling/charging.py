"""Warm-pack DC charging. See docs/calibration.md for inputs and checks."""

import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

# DC connector output to energy retained in the pack (EVKX convention).
EFFICIENCY = 0.95


@dataclass(frozen=True)
class Curve:
    name: str
    usable_kwh: float
    # Sparse fitted breakpoints (SOC percent, kW at the connector).
    knots: tuple[tuple[int, float], ...]

    def __post_init__(self):
        if not self.knots or self.knots[0][0] != 0 or self.knots[-1][0] != 100:
            raise ValueError("Charging curve must span 0 to 100 percent")
        previous = -1
        for soc, kw in self.knots:
            if not previous < soc <= 100 or not 0 < kw < math.inf:
                raise ValueError("Expected ordered SOC and finite positive power")
            previous = soc

    def at(self, station_kw: float, *, power_factor=1.0):
        """Apply pack derating before clipping to the station's DC limit."""
        if not 0 < power_factor <= 1:
            raise ValueError("Charging power factor must be in (0, 1]")
        knots = self.knots
        if power_factor != 1:
            knots = tuple((x, p * power_factor) for x, p in knots)
        return _integrate(knots, station_kw)


@lru_cache(maxsize=256)
def _integrate(knots, station_kw):
    """Integrate after inserting every crossing of the station limit."""
    if not 0 < station_kw < math.inf:
        raise ValueError("Station power must be positive and finite")
    x, p = np.asarray(knots, dtype=float).T
    x = x / 100
    crosses = (p[1:] > station_kw) & (p[:-1] < station_kw) | (p[1:] < station_kw) & (
        p[:-1] > station_kw
    )
    extra = (
        x[:-1][crosses]
        + (station_kw - p[:-1][crosses]) * np.diff(x)[crosses] / np.diff(p)[crosses]
    )
    # A derated knot can differ from the limit by a single rounding unit.
    # Its intersection may round back onto the same SOC. A duplicate knot
    # would create a zero-width interval and poison all later durations.
    soc = np.unique(np.concatenate([x, extra]))
    power = np.minimum(np.interp(soc, x, p), station_kw) * EFFICIENCY
    return Integral(soc, power)


class Integral:
    """Cumulative minutes per usable kWh, parameterized by fractional SOC."""

    def __init__(self, soc, power):
        self.x = soc
        self.power = power[:-1]
        self.slope = np.diff(power) / np.diff(soc)
        self.starts = np.r_[
            0, np.cumsum(self._area(np.diff(soc), self.power, self.slope))
        ]

    @staticmethod
    def _area(dx, p, slope):
        # Integral of 60/(p + slope*x), including the constant-power limit.
        return 60 * np.divide(
            np.log1p(dx * slope / p),
            slope,
            out=np.asarray(dx / p).copy(),
            where=slope != 0,
        )

    def _segment(self, soc):
        soc = np.asarray(soc, dtype=float)
        if not np.all(np.isfinite(soc) & (soc >= -1e-10) & (soc <= 1 + 1e-10)):
            raise ValueError("SOC must be between zero and one")
        soc = np.clip(soc, 0, 1)
        idx = np.searchsorted(self.x[1:-1], soc)
        return soc, idx

    def minutes_per_kwh(self, soc):
        """Marginal time per additional pack kWh at fractional SOC."""
        soc, idx = self._segment(soc)
        return 60 / (self.power[idx] + self.slope[idx] * (soc - self.x[idx]))

    def cumulative(self, soc):
        soc, idx = self._segment(soc)
        return self.starts[idx] + self._area(
            soc - self.x[idx], self.power[idx], self.slope[idx]
        )

    def minutes(self, arrival, departure, capacity):
        """Arrival and departure are battery kWh, scalar or scenario arrays."""
        if not 0 < capacity < math.inf or np.any(
            np.asarray(departure) < np.asarray(arrival) - 1e-10
        ):
            raise ValueError("Invalid capacity or charging interval")
        return capacity * (
            self.cumulative(np.asarray(departure) / capacity)
            - self.cumulative(np.asarray(arrival) / capacity)
        )


class SessionCurves:
    """One scaled vehicle curve per scenario, capped at the same DC station.

    A single draw persists throughout each session. The scaled curve may
    cross the cap at different SOCs in different scenarios. Integrate every
    crossing analytically, including those on rising sections of the curve.
    """

    def __init__(self, curve, station_kw, factors):
        self.factors = np.asarray(factors, dtype=float)
        if (
            not 0 < station_kw < math.inf
            or self.factors.ndim != 1
            or self.factors.size == 0
            or not np.all(np.isfinite(self.factors) & (self.factors > 0))
        ):
            raise ValueError(
                "Expected a positive station rating and positive session factors"
            )
        self.limit = station_kw
        peak = max(p for _, p in curve.knots)
        self.nominal = curve.at(peak)
        self.starts = None
        if peak * self.factors.max() > station_kw:
            # One column per scenario. Reuse these cumulative times for all
            # arrival inventories and charge targets at this station.
            self.starts = np.zeros((len(curve.knots), len(self.factors)))
            for i, dx in enumerate(np.diff(self.nominal.x)):
                self.starts[i + 1] = self.starts[i] + self._area(i, dx)

    def power_kw(self, soc):
        """Actual DC input at a fractional SOC, after the station cap."""
        s, i = self.nominal._segment(soc)
        rate = self.nominal.power[i] + self.nominal.slope[i] * (s - self.nominal.x[i])
        return np.minimum(self.limit, rate * self.factors / EFFICIENCY)

    def _area(self, i, dx):
        # Integrate each linear interval starting from its lower-power end.
        # The part below the cap has length 'free' even on a taper.
        delta = self.nominal.slope[i] * dx
        low = (self.nominal.power[i] + np.minimum(0, delta)) * self.factors
        slope = np.abs(self.nominal.slope[i]) * self.factors
        cap = self.limit * EFFICIENCY
        crossing = np.divide(cap - low, slope, out=np.zeros_like(low), where=slope != 0)
        free = np.where(low + slope * dx <= cap, dx, np.clip(crossing, 0, dx))
        return Integral._area(free, low, slope) + 60 * (dx - free) / cap

    def _cumulative(self, soc):
        if self.starts is None:
            return self.nominal.cumulative(soc) / self.factors
        s, i = self.nominal._segment(soc)
        return self.starts[i, np.arange(len(self.factors))] + self._area(
            i, s - self.nominal.x[i]
        )

    def minutes(self, arrival, departure, capacity):
        """Exact charging minutes for scalar or scenario-specific pack kWh."""
        arrival, departure = np.asarray(arrival), np.asarray(departure)
        if (
            not 0 < capacity < math.inf
            or any(
                a.ndim and a.shape != self.factors.shape for a in (arrival, departure)
            )
            or np.any(departure < arrival - 1e-10)
        ):
            raise ValueError("Invalid capacity or charging interval")
        return capacity * (
            self._cumulative(departure / capacity)
            - self._cumulative(arrival / capacity)
        )


CURVES = {
    "ioniq5": Curve(
        "Hyundai Ioniq 5 LR 2WD (77.4 gross)",
        74,
        (
            (0, 50),
            (1, 205),
            (5, 217),
            (15, 223),
            (35, 227),
            (46, 233),
            (48, 186),
            (65, 188),
            (70, 184),
            (71, 168),
            (76, 157),
            (81, 158),
            (83, 122),
            (85, 122),
            (87, 82),
            (90, 63),
            (95, 40),
            (98, 23),
            (100, 12),
        ),
    ),
    "model3": Curve(
        "Tesla Model 3 LR (LG 5L)",
        75,
        (
            (0, 100),
            (5, 108),
            (6, 230),
            (10, 249),
            (15, 249),
            (30, 184),
            (40, 140),
            (50, 96),
            (55, 84),
            (65, 71),
            (80, 45),
            (90, 30),
            (95, 26),
            (97, 25),
            (99, 18),
            (100, 13),
        ),
    ),
    "id4": Curve(
        "Volkswagen ID.4 Pro (82 gross)",
        77,
        (
            (0, 50),
            (1, 131),
            (15, 140),
            (35, 136),
            (45, 125),
            (60, 127),
            (65, 115),
            (73, 106),
            (80, 73),
            (87, 31),
            (93, 31),
            (95, 24),
            (100, 20),
        ),
    ),
    "leaf": Curve(
        "Nissan Leaf (40 gross)",
        36,
        (
            (0, 25),
            (5, 40),
            (10, 46),
            (30, 46),
            (45, 42),
            (50, 39),
            (60, 28),
            (80, 8),
            (85, 6),
            (90, 3),
            (92, 3),
            (93, 2),
            (96, 2),
            (97, 1),
            (100, 1),
        ),
    ),
}
