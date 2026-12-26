"""Opt-in local histograms. No trace storage, identifiers or network calls."""

import math
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from .calibration import calibrated_cdf, model, posterior, ratio_bin
from .graph import cost

MIN_COUNT = 5
HALF_LIFE_DAYS = 28
STALE_DAYS = 56


class DeviceHistogram:
    """Group map-matched pace ratios by directed arc, week and local hour."""

    def __init__(self):
        self._enabled = False
        self._bins = {}

    def opt_in(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("Consent must be explicit")
        self._enabled = enabled
        if not enabled:
            self.clear()

    def clear(self):
        self._bins.clear()

    def add(self, arc, day, hour, ratio):
        if not self._enabled:
            return
        if (
            type(arc) is not int
            or arc < 0
            or type(hour) is not int
            or not 0 <= hour < 24
        ):
            raise ValueError("Invalid arc or hour")
        if type(day) is not date or not 0 < ratio < math.inf:
            raise ValueError("Expected date and positive travel time / free-flow time")
        week = day - timedelta(days=day.weekday())
        counts = self._bins.setdefault((arc, hour, week), np.zeros(65, dtype=np.int64))
        counts[ratio_bin(max(1, ratio))] += 1

    def export(self, network):
        """Suppress small counts. This alone does not ensure anonymity."""
        rows = []
        for (arc, hour, week), counts in sorted(self._bins.items()):
            if counts.sum() < MIN_COUNT:
                continue
            edge = network.arcs[arc]
            rows.append(
                {
                    "arc": arc,
                    "way": int(edge["way"]),
                    "head": int(edge["head"]),
                    "hour": hour,
                    "week": week.isoformat(),
                    "counts": counts.tolist(),
                }
            )
        return {"version": 1, "histograms": rows}


@dataclass(frozen=True)
class Evidence:
    samples: int
    age_days: int
    weight: float
    cdf: np.ndarray
    expected_excess: float


class Observations:
    """Pool recent local data towards the historical hourly prior."""

    def __init__(self, network, payload, as_of):
        if (
            not isinstance(payload, dict)
            or payload.get("version") != 1
            or not isinstance(payload.get("histograms"), list)
        ):
            raise ValueError("Expected aggregate version 1")
        grouped = {}
        for row in payload["histograms"]:
            arc = row.get("arc")
            hour = row.get("hour")
            if (
                type(arc) is not int
                or not 0 <= arc < len(network.arcs)
                or type(hour) is not int
                or not 0 <= hour < 24
            ):
                raise ValueError("Invalid aggregate key")
            edge = network.arcs[arc]
            if edge["way"] != row.get("way") or edge["head"] != row.get("head"):
                raise ValueError("Aggregate is for a different graph")
            week = date.fromisoformat(row.get("week", ""))
            age = (as_of - week).days
            values = np.asarray(row.get("counts"))
            if (
                week.weekday() != 0
                or age < 0
                or values.shape != (65,)
                or values.dtype.kind not in "iu"
                or np.any(values < 0)
                or np.any(values > 1e9)
                or values.sum() < MIN_COUNT
            ):
                raise ValueError("Invalid aggregate week or histogram")
            grouped.setdefault((arc, hour), []).append((age, values))
        spec = model()["traffic"]
        prior = np.asarray(spec["probabilities"])
        self.excess = np.asarray(spec["ratios"]) - 1
        self.as_of = as_of
        self.data = {}
        self.arcs = {k[0] for k in grouped}
        for (arc, hour), records in grouped.items():
            weighted = sum(v * (2 ** (-age / HALF_LIFE_DAYS)) for age, v in records)
            mass = spec["prior_mass"]
            p = posterior(weighted, prior[hour], mass)
            weight = float(weighted.sum() / (weighted.sum() + mass))
            # The calibration data have 276 windows per sensor-hour. Fade
            # the empirical correction as local evidence disappears.
            strength = min(1.0, weight * (276 + mass) / 276)
            cutoff = 0.95 + strength * (spec["tail_cutoff"] - 0.95)
            cdf = calibrated_cdf(p, cutoff)
            cdf[-1] = 1.0
            expected = float(np.diff(np.r_[0.0, cdf]) @ self.excess)
            self.data[arc, hour] = Evidence(
                sum(int(v.sum()) for _, v in records),
                min(age for age, _ in records),
                weight,
                cdf,
                expected,
            )

    def penalties(self, network, driving):
        """Extra departure-hour congestion for an additional road candidate."""
        hour = int(driving.req.departure_hour)
        penalties = {}
        for (arc, h), evidence in self.data.items():
            if h != hour:
                continue
            row = network.arcs[arc : arc + 1]
            base = cost(driving.base["normal"], row)[0]
            delay = cost(driving.delay, row)[0]
            scale = (
                1 - evidence.weight
            ) * delay + evidence.weight * base * driving.req.traffic_scale
            extra = scale * evidence.expected_excess - delay * driving.slowdown[hour]
            if extra > 1e-6:
                penalties[arc] = float(extra)
        return penalties
