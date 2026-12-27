"""Travel and energy metrics for the continental EV planner."""

import math
from dataclasses import dataclass, field

import numpy as np

from ..charging import CURVES, EFFICIENCY
from ..model import SIGMA, Request, energy_factor
from .calibration import consumption, model
from .clock import instant
from .graph import ASSUMED, LINK, LOCAL, SIGNAL, TABLE_SHAPE, TOLL, cost
from .stations import AFDC_AC, COMPATIBLE
from .weather import Conditions, acceptance


@dataclass(frozen=True)
class Trip(Request):
    """Distances in km, energy in kWh, prices in EUR and time in minutes."""

    capacity: float | None = None
    battery: float | None = None
    departure_hour: float = 12
    departure: str | None = None
    use_terrain: bool = True
    eco_kmh: float | None = None
    adaptive_speed: bool = False
    station_links: bool = False
    via_minutes: float | None = None
    charge_step: int | None = None
    charger_kw: float = 350
    ac_kw: float | None = None
    ac_plug: str | None = None
    power_factor: float = 1.0
    consumption_factor: float = 1.0
    hvac_kw: float = 0.0
    energy_sigma: float = SIGMA
    # Conditions is immutable. None explicitly reproduces the earlier benchmarks.
    conditions: Conditions | None = field(default_factory=Conditions)
    plug: str | None = None
    home_price: float = 0.32
    public_price: float = 0.50
    session_fee: float = 1.0
    toll_per_km: float = 0.08
    queue: float = 2.0
    connect: float = 3.0
    traffic_scale: float = 1.0
    deviation_km: float = 0.0
    deviation_minutes: float | None = None
    deviation_euros: float | None = None
    samples: int = 4096
    deadline_validation: float | None = None
    reach_margin_se: float = 0.0
    unavailable: tuple[str, ...] = ()

    def __post_init__(self):
        if self.conditions is not None and not isinstance(self.conditions, Conditions):
            raise ValueError("Expected Conditions for weather scenarios")
        if self.departure is not None:
            instant(self.departure)
        if self.curve not in CURVES:
            raise ValueError("Invalid vehicle profile")
        if self.capacity is None:
            object.__setattr__(self, "capacity", CURVES[self.curve].usable_kwh)
        if self.battery is None:
            object.__setattr__(self, "battery", self.capacity * 0.8)
        super().__post_init__()
        if self.via_minutes is not None and not 0 <= self.via_minutes < math.inf:
            raise ValueError("Charger search allowance must be finite and nonnegative")
        if self.charge_step is not None and (
            type(self.charge_step) is not int or not 1 <= self.charge_step <= 100
        ):
            raise ValueError(
                "Charge step must be an integer from 1 to 100 percentage points"
            )
        if self.deadline_validation is not None and (
            self.mode != "deadline" or not 0 < self.deadline_validation < 1
        ):
            raise ValueError(
                "Deadline validation requires deadline mode and a confidence level in (0, 1)"
            )
        if not 0 < self.power_factor <= 1:
            raise ValueError("Charging power factor must be in (0, 1]")
        if not 0 <= self.hvac_kw < math.inf:
            raise ValueError(
                "Cabin heating or cooling power must be finite and nonnegative"
            )
        if not 0 < self.consumption_factor < math.inf or not 0 < self.energy_sigma <= 1:
            raise ValueError(
                "Expected positive consumption factor and energy log standard deviation in (0, 1]"
            )
        if self.plug is not None and self.plug not in COMPATIBLE.values():
            raise ValueError("Invalid DC connector")
        if self.eco_kmh is not None and not 50 <= self.eco_kmh <= 150:
            raise ValueError("Eco cruise target must be between 50 and 150 km/h")
        if self.ac_kw is not None and not 0 < self.ac_kw <= 19.2:
            raise ValueError("Level 2 onboard input must be in (0, 19.2] kW")
        if self.ac_plug is not None and (
            self.ac_plug not in AFDC_AC.values() or self.ac_kw is None
        ):
            raise ValueError(
                "Choose an AC connector together with the onboard AC limit"
            )
        if (
            not 0 <= self.departure_hour < 24
            or type(self.samples) is not int
            or not 1 <= self.samples <= 100000
            or type(self.seed) is not int
        ):
            raise ValueError("Use a departure hour in [0,24) and 1 to 100000 scenarios")
        if not 0 <= self.reach_margin_se < math.inf or (
            self.reach_margin_se and (not self.conditions or self.samples < 2)
        ):
            raise ValueError(
                "A positive reach margin requires weather and at least two draws. "
                "Use a finite nonnegative number of Monte Carlo standard errors."
            )
        for value in (
            self.home_price,
            self.public_price,
            self.session_fee,
            self.toll_per_km,
            self.queue,
            self.connect,
            self.traffic_scale,
            self.deviation_km,
            self.deviation_minutes,
            self.deviation_euros,
        ):
            if value is not None and not 0 <= value < math.inf:
                raise ValueError(
                    "Prices, times and fallback limits must be finite and nonnegative"
                )
        if self.deviation_minutes is None and (
            self.deviation_km or self.deviation_euros is not None
        ):
            raise ValueError(
                "Flexible fallback requires both a distance and time limit"
            )

    @property
    def connector(self):
        return self.plug or COMPATIBLE[self.curve]

    @property
    def ac_connector(self):
        if self.ac_kw is None:
            return None
        return self.ac_plug or ("nacs-ac" if self.curve == "model3" else "j1772")

    @property
    def flexible(self):
        return self.deviation_minutes is not None

    def power_limit(self, station):
        if station.is_ac:
            if station.plug != self.ac_connector:
                raise ValueError("Incompatible AC station")
            return min(self.ac_kw, station.kw)
        return min(self.charger_kw, station.kw)

    @staticmethod
    def efficiency(station):
        return AC_EFFICIENCY if station.is_ac else EFFICIENCY

    def charging(self, station):
        limit = self.power_limit(station)
        if station.is_ac:
            # The curve uses DC input kW. Preserve its pack-side acceptance
            # bound and convert AC input to the equivalent DC connector kW.
            limit *= AC_EFFICIENCY / EFFICIENCY
        factor = self.power_factor
        if self.conditions:
            temp = self.conditions.temperature_c + self.conditions.pack_warming_c
            factor *= float(acceptance(temp))
        return CURVES[self.curve].at(limit, power_factor=factor)


# Columns in a per-segment additive summary.
KM, BASE, DELAY, ENERGY, TOLLED, ESTIMATED = range(6)
MODES = ("normal", "steady", "eco")
AC_EFFICIENCY = 0.90


def hourly_slowdown():
    spec = model()["traffic"]
    return np.array(spec["probabilities"]) @ (np.array(spec["ratios"]) - 1)


class Driving:
    """Profile-specific tables used for both path generation and rescoring."""

    def __init__(self, req, *, diversion=None, cruise_mph=None):
        if cruise_mph is not None and not 0 < cruise_mph < math.inf:
            raise ValueError("Cruise ceiling must be positive and finite")
        self.cruise_mph = cruise_mph
        self.req = req
        self.diversion = diversion
        self.home_stock = req.battery if diversion is None else diversion.initial_stock
        self.slowdown = hourly_slowdown()
        self.factor = energy_factor(req, req.energy_sigma)
        # One conservative flat-road deviation model for all legs. The
        # reserve is derived from allowed distance, never an extra fixed SOC.
        self.deviation_rate = (
            float(consumption(req.curve, 125.0, 0.0)) + req.hvac_kw / 125
        ) * req.consumption_factor
        road, speed, flags = np.indices(TABLE_SHAPE[:-1])
        speed = np.maximum(1, speed)
        ramp = flags & LINK != 0
        local = flags & LOCAL != 0
        urban = np.array([0.0, 0.2, 0.6, 0.75, 0.9, 1, 1, 1, 1, 1, 1])[road]
        # Fixed delays are explicit assumptions (signals, turns, access roads).
        fixed = 0.28 * ((flags & SIGNAL) != 0) + 0.03 * ramp + 0.08 * local
        slow = (0.15 + 0.28 * urban) * req.traffic_scale
        flow = np.where(ramp, 0.80, 1.0 - 0.15 * urban)
        flow = np.where(local, 0.5, flow)
        self.speed = {}
        self.base = {}
        self.energy = {}
        self.delay = np.stack([60 / speed * slow, np.zeros_like(slow)], axis=-1)
        # A fixed nominal duration keeps energy additive and independent
        # of the simulation draws. Congestion is evaluated at departure.
        delay = self.delay * self.slowdown[int(req.departure_hour)]
        for mode, fraction in zip(MODES, (1.0, 0.91, 0.82), strict=True):
            target = np.minimum(speed, np.maximum(50, speed * fraction))
            if mode == "eco" and req.eco_kmh is not None:
                target = np.minimum(target, req.eco_kmh)
            if cruise_mph is not None:
                target = np.minimum(target, cruise_mph * 1.609344)
            self.speed[mode] = target
            v = target * flow
            self.base[mode] = np.stack([60 / v, fixed], axis=-1)
            flat = consumption(req.curve, v, urban)
            if req.hvac_kw:
                flat += req.hvac_kw * (self.base[mode][..., 0] + delay[..., 0]) / 60
            coefficients = [flat, (0.7 + req.hvac_kw) * fixed / 60]
            if req.use_terrain:
                # A grade of 1 per mille means a rise of one meter per km.
                gravity = model()["energy"]["test_kg"][req.curve] * 9.80665 / 3_600_000
                coefficients.extend(
                    [
                        np.full_like(flat, gravity / 0.90),
                        np.full_like(flat, gravity * 0.60),
                        flat * 0.75,
                    ]
                )
            self.energy[mode] = np.stack(coefficients, axis=-1) * req.consumption_factor
        self.tolls = np.stack(
            [req.toll_per_km * ((flags & TOLL) != 0), np.zeros_like(urban)], axis=-1
        )
        self.time = self.base["normal"] + delay

    def range_metric(self):
        """Minimize demand per arc over the three allowed cruising policies.

        A slower target can raise auxiliary use at low speed. The uphill
        term is constant across policies, and the bounded downhill credit
        preserves the ordering of flat energy. Fixed delays are identical.
        """
        if "range" not in self.energy:
            for rates in (self.base, self.energy, self.speed):
                rates["range"] = rates["normal"].copy()
            for mode in MODES[1:]:
                lower = self.energy[mode][..., 0] < self.energy["range"][..., 0]
                for rates in (self.base, self.energy, self.speed):
                    rates["range"][lower] = rates[mode][lower]
        return self.energy["range"]

    def metrics(self):
        # Generalized travel weight omits fixed stop costs, which are handled
        # by the charging search. All weights are nonnegative.
        generalized = self.energy["normal"] * max(
            0.001, self.req.home_price / AC_EFFICIENCY
        )
        generalized[..., :2] += self.time * self.req.vot + self.tolls
        metrics = {
            "time": self.time,
            "energy": self.energy["eco"],
            "generalized": generalized,
        }
        if self.req.mode in ("averse", "deadline"):
            traffic = model()["traffic"]
            cdf = np.cumsum(traffic["probabilities"][int(self.req.departure_hour)])
            tail = traffic["ratios"][np.searchsorted(cdf, 0.95)] - 1
            metrics["reliable"] = self.base["normal"] + self.delay * tail
        return metrics

    def lower_weights(self, metric):
        """Time and energy coefficients for the optional landmark index."""
        energy = (
            self.req.consumption_factor
            if self.req.use_terrain and self.cruise_mph is None
            else 0
        )
        if metric == "energy":
            # The index bounds the stock speed menu. A slower eco speed can
            # cost less than that bound. Use geographic A* on this metric.
            if self.req.eco_kmh is not None:
                return (0, 0)
            return (0, energy)
        if metric == "generalized":
            return (
                self.req.vot,
                max(0.001, self.req.home_price / AC_EFFICIENCY) * energy,
            )
        return (1, 0)

    def summarize(self, arcs, mode):
        km = arcs["dm"] * 0.0001
        return np.stack(
            (
                km,
                cost(self.base[mode], arcs),
                cost(self.delay, arcs),
                cost(self.energy[mode], arcs),
                km * ((arcs["flags"] & TOLL) != 0),
                km * ((arcs["flags"] & ASSUMED) != 0),
            ),
            axis=-1,
        )

    def path_totals(self, network, paths, modes):
        """Accumulate each road path in traversal order for several speeds."""
        totals = np.zeros((len(paths), len(modes), 6))
        if not paths:
            return totals
        if hasattr(network, "path_sums"):
            # Distances and congestion exposure do not depend on speed.
            fields = [self.delay]
            for mode in modes:
                fields.extend((self.base[mode], self.energy[mode]))
            values = network.path_sums(paths, fields)
            totals[:, :, (KM, TOLLED, ESTIMATED, DELAY)] = values[:, None, :4]
            totals[:, :, BASE] = values[:, 4::2]
            totals[:, :, ENERGY] = values[:, 5::2]
        else:
            # Small in-memory graphs also work without the native engine.
            groups = np.repeat(np.arange(len(paths)), [len(path) for path in paths])
            edges = network.arcs[np.concatenate(paths)]
            for col, mode in enumerate(modes):
                np.add.at(totals[:, col], groups, self.summarize(edges, mode))
        return totals

    def approach(self, meters):
        km = meters / 1000
        return np.array(
            [
                km,
                60 * km / 15,
                0,
                km
                * (consumption(self.req.curve, 15.0, 1.0) + self.req.hvac_kw / 15)
                * self.req.consumption_factor,
                0,
                km,
            ]
        )

    def reserve(self, distance, first=False):
        if not distance:
            return 0.0
        km = self.req.deviation_km
        if first and self.diversion:
            km -= self.diversion.spent_km + max(0, distance - self.diversion.to_stop_km)
        return max(0.0, km) * self.deviation_rate

    def required(self, energy, distance, first=False):
        return (energy + self.reserve(distance, first)) * self.factor
