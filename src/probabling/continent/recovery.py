"""One missed or unavailable stop, evaluated at the current progress point."""

import math
from dataclasses import dataclass, replace
from datetime import timedelta

from .clock import instant
from .graph import cost, distance_table
from .planner import Outcome


@dataclass(frozen=True)
class Incident:
    """The original remaining plan includes the unavailable charging session.

    Overruns already incurred are separate from the remaining-plan comparison.
    The driver supplies observed energy, elapsed time and the unused portion
    of starting stock. Purchased stock already paid for incurs no second fee.
    """

    failed_site: str
    battery: float
    initial_stock: float
    elapsed_minutes: float
    to_stop_km: float
    remaining_km: float
    remaining_minutes: float
    remaining_euros: float
    completed_stops: int = 0
    spent_km: float = 0
    spent_minutes: float = 0
    spent_euros: float = 0

    def __post_init__(self):
        if not isinstance(self.failed_site, str) or not self.failed_site:
            raise ValueError("Provide the unavailable site ID")
        if type(self.completed_stops) is not int or self.completed_stops < 0:
            raise ValueError("Invalid completed stop count")
        for key, value in vars(self).items():
            if key != "failed_site" and not 0 <= value < math.inf:
                raise ValueError("Recovery measurements must be finite and nonnegative")
        if self.initial_stock > self.battery or self.to_stop_km > self.remaining_km:
            raise ValueError("Inconsistent remaining journey or battery inventory")

    def overruns(self, ev):
        return {
            "added_km": self.spent_km
            + max(
                0, ev["km"] - self.remaining_km, ev["legs"][0]["km"] - self.to_stop_km
            ),
            "added_minutes": self.spent_minutes
            + max(0, ev["minutes"] - self.remaining_minutes),
            "added_euros": self.spent_euros
            + max(0, ev["euros"] - self.remaining_euros),
        }

    def permits_first_leg(self, km, req):
        return self.spent_km + max(0, km - self.to_stop_km) <= req.deviation_km + 1e-10

    def approaches(self, network, origin, sites, driving):
        """Find short and fast access paths independent of the onward route."""
        req = driving.req
        limit = self.to_stop_km + req.deviation_km - self.spent_km
        if limit < 0:
            return {}
        shortest = network.approaches(origin, sites, distance_table(), limit + 1e-10)
        paths = {}
        minutes = 0.0
        for node, ids in shortest.items():
            arcs = network.arcs[ids]
            km = float(arcs["dm"].sum()) / 10000 + sites[node].meters / 1000
            if self.permits_first_leg(km, req):
                paths[node] = [tuple(ids)]
                minutes = max(minutes, float(cost(driving.time, arcs).sum()))
        # The fastest path cannot take longer than the shortest-distance
        # path to that same junction. One bounded sweep covers all sites.
        if paths:
            fastest = network.approaches(origin, paths, driving.time, minutes + 1e-9)
            for node, ids in fastest.items():
                km = float(network.arcs[ids]["dm"].sum()) / 10000
                if (
                    self.permits_first_leg(km + sites[node].meters / 1000, req)
                    and tuple(ids) != paths[node][0]
                ):
                    paths[node].append(tuple(ids))
        return paths

    def accepts(self, ev, req):
        if not req.flexible or ev["stops"] == 0:
            return False
        extra = self.overruns(ev)
        return (
            extra["added_km"] <= req.deviation_km + 1e-10
            and extra["added_minutes"] <= req.deviation_minutes + 1e-10
            and (
                req.deviation_euros is None
                or extra["added_euros"] <= req.deviation_euros + 1e-10
            )
        )


def recover(planner, current, destination, req, incident):
    """Return a qualifying replacement or an alert with no automatic reroute."""

    if incident.initial_stock > req.battery or incident.battery > req.capacity:
        raise ValueError(
            "Recovery inventory exceeds starting stock or battery capacity"
        )

    def alert(reason):
        return Outcome(
            replace(req, battery=incident.battery),
            current,
            destination,
            status="alert",
            diagnostics={
                "reason": reason,
                "failed_site": incident.failed_site,
                "elapsed_minutes": incident.elapsed_minutes,
            },
        )

    if not req.flexible:
        return alert("strict_fallback")
    if not any(
        site.name == incident.failed_site for site in planner.station_records(req)
    ):
        return alert("unknown_site")
    stops = req.max_stops
    if stops is not None:
        stops -= incident.completed_stops
        if stops <= 0:
            return alert("stop_limit")
    remaining = req.deadline
    if remaining is not None:
        remaining -= incident.elapsed_minutes
        if remaining < 0 and req.mode == "deadline":
            return alert("deadline")
        remaining = max(0, remaining)
    revision = replace(
        req,
        battery=incident.battery,
        departure=(
            instant(req.departure) + timedelta(minutes=incident.elapsed_minutes)
        ).isoformat()
        if req.departure
        else None,
        departure_hour=(req.departure_hour + incident.elapsed_minutes / 60) % 24,
        deadline=remaining,
        max_stops=stops,
        unavailable=(*req.unavailable, incident.failed_site),
    )
    result = planner.solve(current, destination, revision, diversion=incident)
    if not result.alternatives:
        if result.status == "deadline_uncertain":
            outcome = alert(result.status)
            outcome.diagnostics["deadline_validation"] = result.diagnostics[
                "deadline_validation"
            ]
            return outcome
        return alert("no_permitted_replacement")
    result.diagnostics["replaces"] = incident.failed_site
    for ev in result.alternatives:
        ev.data["deviation"] = incident.overruns(ev)
        ev.data["total_minutes_from_original_departure"] = (
            ev["minutes"] + incident.elapsed_minutes
        )
    return result
