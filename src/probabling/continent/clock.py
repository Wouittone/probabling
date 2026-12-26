"""Elapsed UTC minutes for deadlines and local time of day for traffic."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import numpy as np


def instant(text):
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is None:
        raise ValueError("An ISO 8601 timestamp needs a UTC offset or Z")
    return stamp.astimezone(UTC)


@lru_cache(maxsize=16384)
def zone(y, x):
    from tzfpy import get_tz

    return ZoneInfo(get_tz(x * 1e-7, y * 1e-7) or "UTC")


def localize(req, point):
    """Resolve the departure hour on a fixed example Wednesday if undated."""
    origin = zone(*point)
    if req.departure:
        when = instant(req.departure).astimezone(origin)
    else:
        when = datetime(2026, 6, 17, tzinfo=origin) + timedelta(
            hours=req.departure_hour
        )
    hour = (
        when.hour * 3600 + when.minute * 60 + when.second + when.microsecond / 1e6
    ) / 3600
    return replace(req, departure=when.isoformat(), departure_hour=hour)


@lru_cache(maxsize=4096)
def offset(location, quarter):
    # Modern North American clock transitions occur on quarter-hour
    # boundaries, including Newfoundland's half-hour offset from UTC.
    t = datetime.fromtimestamp(quarter * 900, location)
    return t.utcoffset().total_seconds() / 3600


class Clock:
    def __init__(self, stamp):
        self.utc = instant(stamp)
        self.hours = self.utc.timestamp() / 3600

    def hours_at(self, point, elapsed):
        location = zone(*point)
        hours = self.hours + elapsed / 60
        quarters = np.floor(hours * 4).astype(np.int64)
        lo, hi = int(quarters.min()), int(quarters.max())
        a = offset(location, lo)
        # No pair of seasonal transitions within a week in this region.
        if hi - lo <= 7 * 96 and a == offset(location, hi):
            return np.floor(hours + a).astype(int) % 24
        unique, inverse = np.unique(quarters, return_inverse=True)
        offsets = np.array([offset(location, int(q)) for q in unique])
        return np.floor(hours + offsets[inverse]).astype(int) % 24

    def arrival(self, point, minutes):
        when = self.utc + timedelta(minutes=minutes)
        return when.astimezone(zone(*point)).isoformat(timespec="seconds")
