"""Common weather, road-load and charging scenarios for the continental model."""

import math
import zlib
from dataclasses import dataclass
from functools import lru_cache, partial
from weakref import proxy

import numpy as np

from ..charging import CURVES, EFFICIENCY, SessionCurves
from .calibration import model

# 0.25 degrees, coordinates stored in ten-millionths of a degree.
CELL = 2_500_000
# Conversion from pounds-force at the wheels to pack kWh/km.
KWH_PER_LBF_KM = 4.448221615 / (3600 * 0.90)
# Median 10–80% cold-soak/nominal power from the seven pairs in argonne.csv.
COLD_RATIO = 81 / 130


def acceptance(temperature_c):
    """Illustrative cold-pack response, normalized at 23 C and above."""
    return COLD_RATIO ** (np.maximum(0, 23 - np.asarray(temperature_c)) / 30)


def log_sd(relative_sd):
    """Convert SD / arithmetic mean to the log SD of a positive multiplier."""
    if not 0 <= relative_sd < math.inf:
        raise ValueError("Relative SD must be finite and nonnegative")
    return math.sqrt(math.log1p(relative_sd * relative_sd))


def mean_one(z, relative_sd):
    """Positive noise parameterized by SD divided by the arithmetic mean."""
    sigma = log_sd(relative_sd)
    return np.exp(sigma * z - 0.5 * sigma**2)


@dataclass(frozen=True)
class Conditions:
    """Scenario assumptions. Wind components are positive toward east/north."""

    temperature_c: float = 15.0
    temperature_sd_c: float = 1.0
    pack_warming_c: float = 0.0
    pressure_kpa: float = 101.325
    pressure_sd_kpa: float = 0.6
    wind_east_mps: float = 0.0
    wind_north_mps: float = 0.0
    wind_sd_mps: float = 1.5
    rolling_relative_sd: float = 0.07
    power_relative_sd: float = 0.03

    def __post_init__(self):
        if not (
            -80 <= self.temperature_c <= 60
            and 0 <= self.temperature_sd_c <= 20
            and 0 <= self.pack_warming_c <= 80
            and 40 <= self.pressure_kpa <= 110
            and 0 <= self.pressure_sd_kpa <= 10
            and -60 <= self.wind_east_mps <= 60
            and -60 <= self.wind_north_mps <= 60
            and 0 <= self.wind_sd_mps <= 20
            and 0 <= self.rolling_relative_sd <= 1
            and 0 <= self.power_relative_sd <= 1
        ):
            raise ValueError("Invalid driving or charging conditions")


class Weather:
    """A fixed weather field shared by all alternatives in one request.

    Nearby roads share a cell. Components common to the trip keep weather
    correlated across cells. Stable keys avoid dependence on search order.
    """

    def __init__(self, network, driving, *, validation=False):
        self.network = network
        self.driving = driving
        self.req = driving.req
        self.settings = self.req.conditions
        self.validation = validation
        # Bound retained scenario vectors on long journeys. Caches are local
        # to a request and independent of the order in which paths are tested.
        size = max(8, 4_000_000 // self.req.samples)

        # Avoid a self -> cache -> bound method -> self cycle. A batch
        # can otherwise retain many entire sets of driving tables until GC.
        def cached(method, count):
            return lru_cache(maxsize=count)(partial(method, proxy(self)))

        self._shared = cached(Weather._normal, 5)
        self._field = cached(Weather._cell, size // 4)
        self._surface = cached(Weather._rolling, size)
        self._road = cached(Weather._demand, size)
        self._cached_session = cached(Weather._session, max(2, size // 20))

    def _normal(self, key):
        seed = np.random.SeedSequence(
            [self.req.seed, zlib.crc32(key.encode())],
            spawn_key=(2, int(self.validation)),
        )
        return np.random.default_rng(seed).standard_normal(self.req.samples)

    def _shock(self, key, location, shared_variance=0.75):
        return math.sqrt(shared_variance) * self._shared(key) + math.sqrt(
            1 - shared_variance
        ) * self._normal(f"{key}/{location}")

    def _cell(self, location):
        c = self.settings
        temp = c.temperature_c + c.temperature_sd_c * self._shock("temp", location)
        pressure = c.pressure_kpa + c.pressure_sd_kpa * self._shock(
            "pressure", location
        )
        # Ideal gas density relative to the reference air used by the road
        # load. Truncate only physically implausible extremes of the priors.
        density = (
            np.maximum(pressure, 10)
            / 101.325
            * 288.15
            / np.maximum(173.15, temp + 273.15)
        )
        east = c.wind_east_mps + c.wind_sd_mps * self._shock("east", location)
        north = c.wind_north_mps + c.wind_sd_mps * self._shock("north", location)
        return temp, density, east / 0.44704, north / 0.44704

    def _rolling(self, location, road):
        shock = self._shock("rolling", (location, road), shared_variance=0.25)
        return mean_one(shock, self.settings.rolling_relative_sd) - 1

    def session(self, station, visit=0):
        """Draw a coherent power curve for each visit at this connector."""
        return self._cached_session(station, visit)

    def _session(self, station, visit):
        c = self.settings
        location = tuple(int(v) for v in self.network.coords[station.node] // CELL)
        temperature = self._field(location)[0] + c.pack_warming_c
        noise = self._normal(f"session/{station.name}/{visit}")
        factor = (
            self.req.power_factor
            * acceptance(temperature)
            * mean_one(noise, c.power_relative_sd)
        )
        # The DC-equivalent limit keeps the same pack acceptance for AC
        # charging. Convert reported connector power back using efficiency.
        limit = (
            self.req.power_limit(station) * self.req.efficiency(station) / EFFICIENCY
        )
        return SessionCurves(CURVES[self.req.curve], limit, factor)

    def demand(self, leg):
        """Conditional mean kWh, one value per weather realization."""
        from .driving import ENERGY

        access = sum(s.meters for s in (leg.station, leg.destination) if s)
        ids = np.asarray(leg.arcs, dtype=np.uint32).tobytes()
        road = self._road(ids, leg.mode, leg.cruise)
        return road + self.driving.approach(access)[ENERGY] if access else road

    def _demand(self, arc_bytes, mode, cruise):
        from .search import Leg

        ids = np.frombuffer(arc_bytes, dtype=np.uint32)
        net, d = self.network, self.driving
        if not len(ids):
            return np.zeros(self.req.samples)
        if mode == "range":
            d.range_metric()
        leg = Leg(None, 0, mode, ids, None, cruise)
        arcs = net.arcs[ids]
        key = (arcs["road"], arcs["speed"], arcs["flags"])
        mph = leg.select(lambda m: 60 / d.base[m][key][:, 0]) / 1.609344
        rates = leg.select(lambda m: d.energy[m][key])
        length = arcs["dm"] * 0.0001
        first = np.searchsorted(net.offsets, ids[0], side="right") - 1
        points = net.coords[np.r_[first, arcs["head"]]].astype(float)
        lat, lon = (points / 1e7).T
        east = ((np.diff(lon) + 180) % 360 - 180) * np.cos(
            np.deg2rad(0.5 * (lat[1:] + lat[:-1]))
        )
        north = np.diff(lat)
        norm = np.hypot(north, east)
        east /= np.where(norm, norm, 1)
        north /= np.where(norm, norm, 1)
        cells = net.coords[arcs["head"]] // CELL
        a, _, c = model()["energy"]["abc"][self.req.curve]
        factor = KWH_PER_LBF_KM * self.req.consumption_factor
        total = np.full(self.req.samples, rates[:, 1].sum())
        # Keep memory linear in the number of draws, even on a continent-
        # spanning path. The correction replaces just A and C*v² in the
        # nominal force. Grade, B*v and accessory loads keep their units.
        for i, (y, x) in enumerate(cells):
            cell = int(y), int(x)
            _, density, wx, wy = self._field(cell)
            along = mph[i] - (east[i] * wx + north[i] * wy)
            across = north[i] * wx - east[i] * wy
            drag = np.maximum(along, 0) * np.sqrt(along**2 + across**2)
            roll = self._surface(cell, int(arcs["road"][i]))
            flat = rates[i, 0] + factor * (
                a * roll + c * (density * drag - mph[i] ** 2)
            )
            if self.req.use_terrain:
                grade = int(arcs["grade"][i])
                flat += np.maximum(
                    -0.75 * flat, grade * rates[i, 2 if grade > 0 else 3]
                )
            total += length[i] * flat
        return total
