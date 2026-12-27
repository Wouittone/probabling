"""Common-scenario evaluation for complete plans, including stop decisions."""

import itertools
import math
import zlib
from dataclasses import dataclass

import numpy as np
from scipy.special import betaincinv, ndtr, ndtri

from ..model import reliability
from .aggregates import STALE_DAYS
from .calibration import model
from .clock import Clock
from .driving import AC_EFFICIENCY, BASE, DELAY, ENERGY, ESTIMATED, KM, TOLLED
from .graph import cost


@dataclass
class Evaluation:
    legs: tuple
    data: dict

    def __getitem__(self, key):
        return self.data[key]


def deadline_lower_bound(hits, n, completion, alpha):
    """One-sided Clopper-Pearson bound, including the chance of noncompletion."""
    if not 0 <= hits <= n or n < 1 or not 0 <= completion <= 1 or not 0 < alpha < 1:
        raise ValueError("Invalid deadline validation counts or probabilities")
    if hits == 0:
        return 0.0
    return float(completion * betaincinv(hits, n - hits + 1, alpha))


class Simulation:
    def __init__(self, network, driving, observations=None, *, validation=False):
        self.observations = observations
        self.network = network
        self.driving = driving
        self.req = driving.req
        self.clock = Clock(self.req.departure) if self.req.departure else None
        n = self.req.samples
        self.validation = validation
        rng = self._rng(self.req.seed)
        self.quantiles = np.maximum(1e-15, rng.random(n))
        self.sigma = self.req.energy_sigma
        self.energy = np.exp(self.sigma * ndtri(self.quantiles) - self.sigma**2 / 2)
        self.shared = rng.standard_normal(n)
        self.cache = {}
        traffic = model()["traffic"]
        cdf = np.array(traffic["probabilities"]).cumsum(axis=1)
        probabilities = (np.arange(4096) + 0.5) / 4096
        self.ppf = (
            np.array(traffic["ratios"])[
                np.array([np.searchsorted(row, probabilities) for row in cdf])
            ]
            - 1
        )

    def _rng(self, seed):
        if self.validation:
            # Separate streams for all drivers of uncertainty, including
            # regional delays and queues that are generated on demand.
            seed = np.random.SeedSequence(seed, spawn_key=(1,))
        return np.random.default_rng(seed)

    def validate_deadlines(self, evaluations):
        """Freeze the candidates before looking at an independent second draw."""
        req = self.req
        eligible = [v for v in evaluations if v["status"] == "ok"]
        if self.validation or req.deadline_validation is None or not eligible:
            raise ValueError("Expected feasible candidates and a validation level")
        replay = Simulation(
            self.network, self.driving, self.observations, validation=True
        )
        # Bonferroni protects all candidates together, so ranking or
        # removing options afterwards needs no independence across plans.
        alpha = (1 - req.deadline_validation) / len(eligible)
        passed = 0
        best_lower = 0.0
        for ev in eligible:
            check = replay.run(ev.legs)
            hits = check["on_time_hits"]
            if len(ev.legs) == 1 and not len(ev.legs[0].arcs):
                # Already at the destination, with no possible trip delay.
                lower = 1.0
            else:
                lower = deadline_lower_bound(
                    hits, req.samples, check["arrival_probability"], alpha
                )
            ev.data["deadline_check"] = {
                "hits": hits,
                "estimate": check["on_time"],
                "lower": lower,
            }
            best_lower = max(best_lower, lower)
            if lower >= req.confidence:
                passed += 1
            else:
                ev.data["status"] = "deadline_uncertain"
        return {
            "level": req.deadline_validation,
            "samples": req.samples,
            "candidates": len(eligible),
            "passed": passed,
            "best_lower": best_lower,
        }

    def _draw(self, region):
        if region not in self.cache:
            rng = self._rng([self.req.seed, zlib.crc32(region.encode())])
            if region.startswith("queue"):
                self.cache[region] = rng.exponential(self.req.queue, self.req.samples)
            else:
                # A Gaussian copula couples the same cells across alternatives
                # and allows a shared citywide shock (a sensitivity assumption).
                normal = 0.5 * self.shared + math.sqrt(0.75) * rng.standard_normal(
                    self.req.samples
                )
                self.cache[region] = np.minimum(4095, (4096 * ndtr(normal)).astype(int))
        return self.cache[region]

    def _travel(self, leg, elapsed, evidence):
        graph = self.network
        arcs = graph.arcs[leg.arcs]
        data = leg.select(lambda m: self.driving.summarize(arcs, m))
        access = self.driving.approach(leg.station.meters if leg.station else 0)
        elapsed += access[BASE]
        if len(arcs):
            # Reevaluate the hour at short block boundaries and always after
            # charging. Chunks avoid materializing roads × scenarios matrices.
            group = np.floor(data[:, BASE].cumsum() / 10)
            start = np.r_[0, np.flatnonzero(np.diff(group)) + 1]
            observed = self.observations
            if observed:
                # Isolate locally observed arcs. Model each at its actual
                # scenario entry hour, even when crossing an hour boundary.
                matched = np.asarray(
                    [i for i, arc in enumerate(leg.arcs) if arc in observed.arcs],
                    dtype=int,
                )
                start = np.unique(
                    np.r_[start, matched, matched[matched + 1 < len(arcs)] + 1]
                )
            blocks = np.add.reduceat(data, start, axis=0)
            cells = graph.coords[arcs["head"][start]] // 2_000_000
            for i, block, (y, x) in zip(start, blocks, cells, strict=True):
                hour = (
                    self.clock.hours_at(graph.coords[arcs["head"][i]], elapsed)
                    if self.clock
                    else ((elapsed / 60 + self.req.departure_hour).astype(int)) % 24
                )
                draw = self._draw(f"cell/{y}/{x}")
                delay = block[DELAY] * self.ppf[hour, draw]
                arc = int(leg.arcs[i])
                if observed and arc in observed.arcs:
                    base = cost(self.driving.base["normal"], arcs[i : i + 1])[0]
                    for h in np.unique(hour):
                        row = observed.data.get((arc, int(h)))
                        if row is None:
                            continue
                        mask = hour == h
                        z = np.searchsorted(row.cdf, (draw[mask] + 0.5) / 4096)
                        scale = (1 - row.weight) * block[
                            DELAY
                        ] + row.weight * base * self.req.traffic_scale
                        delay[mask] = scale * observed.excess[z]
                        evidence["rows"][arc, int(h)] = row
                        km = float(mask.mean() * block[KM])
                        evidence["km"] += km
                        if row.age_days >= STALE_DAYS:
                            evidence["stale_km"] += km
                elapsed += block[BASE] + delay
        if leg.destination:
            approach = self.driving.approach(leg.destination.meters)
            elapsed += approach[BASE]
            access += approach
        return data.sum(axis=0) + access

    def _reliability(self, legs):
        # A target is a floor on departure inventory. With one shared
        # multiplicative consumption draw, inventory is the maximum over
        # all earlier targets minus demand since each. Each success event is
        # an interval starting at zero. Its intersection takes the minimum.
        alternatives = []
        success = reserve_success = 1.0
        chances = []
        for i, leg in enumerate(legs):
            arcs = self.network.arcs[leg.arcs]
            demand = leg.select(lambda m, arcs=arcs: cost(self.driving.energy[m], arcs))
            energy = float(demand.sum())
            distance = int(arcs["dm"].sum()) / 10000
            for site in (leg.station, leg.destination):
                if site:
                    distance += site.meters / 1000
                    energy += float(self.driving.approach(site.meters)[ENERGY])
            extra = self.driving.reserve(distance, first=i == 0)
            alternatives.append((leg.target, 0.0))
            alternatives = [(kwh, used + energy) for kwh, used in alternatives]
            chance = max(reliability(a, b + extra, self.sigma) for a, b in alternatives)
            success = min(
                success, max(reliability(a, b, self.sigma) for a, b in alternatives)
            )
            reserve_success = min(reserve_success, chance)
            chances.append((chance, extra))
        return success, reserve_success, chances

    def run(self, legs):
        req = self.req
        if any(leg.mode == "range" for leg in legs):
            self.driving.range_metric()
        if (
            not legs
            or legs[0].station is not None
            or legs[0].target != req.battery
            or legs[-1].destination is not None
            or any(not 0 <= leg.target <= req.capacity for leg in legs)
        ):
            raise ValueError("Invalid journey endpoints or departure energy")
        for inbound, outbound in itertools.pairwise(legs):
            site = outbound.station
            if (
                not site
                or site != inbound.destination
                or site.plug not in (req.connector, req.ac_connector)
                or site.name in req.unavailable
            ):
                raise ValueError("Mismatched or unavailable charging stop")
        success, reserve_success, chances = self._reliability(legs)
        # Report time and cost conditional on completion. Unreachable plans
        # are diagnostics only. Truncate the shared quantiles to the exact
        # success region, so no failed journey can contribute a cheap score.
        if 0 < success < 1:
            energy_draw = np.exp(
                self.sigma * ndtri(self.quantiles * success) - self.sigma**2 / 2
            )
        else:
            energy_draw = self.energy
        inventory = np.full(req.samples, req.battery, dtype=float)
        elapsed = np.zeros(req.samples)
        pause = np.zeros_like(elapsed)
        paid = np.zeros_like(elapsed)
        charged = np.zeros_like(elapsed)
        km = energy = estimated = toll = 0.0
        steps = []
        evidence = {"km": 0.0, "stale_km": 0.0, "rows": {}}
        for leg, (chance, extra) in zip(legs, chances, strict=True):
            s = leg.station
            stop = None
            if s:
                target = np.maximum(inventory, leg.target)
                kwh = target - inventory
                plugs = kwh > 1e-8
                net_minutes = req.charging(s).minutes(inventory, target, req.capacity)
                stop_time = net_minutes + plugs * (
                    req.connect + self._draw("queue/" + s.name)
                )
                stop = {
                    "id": s.name,
                    "label": s.label,
                    "reported_hours": s.hours,
                    "connector": s.plug,
                    "node": s.node,
                    "coordinates": [s.lat, s.lon],
                    "kw": req.power_limit(s),
                    "input_kwh": float(kwh.mean()) / req.efficiency(s),
                    "estimated_kw": s.estimated,
                    "verified": s.verified,
                    "access_m": s.meters,
                    "arrival_min": float(elapsed.mean()),
                    "arrival_kwh": float(inventory.mean()),
                    "target_kwh": leg.target,
                    "added_kwh": float(kwh.mean()),
                    "minutes": float(stop_time.mean()),
                    "plug_minutes": float(net_minutes.mean()),
                    "probability_of_charging": float(plugs.mean()),
                }
                charged += kwh
                paid += (
                    plugs * req.session_fee + kwh * req.public_price / req.efficiency(s)
                )
                pause += stop_time
                elapsed += stop_time
                inventory = target
            start = float(elapsed.mean())
            summary = self._travel(leg, elapsed, evidence)
            distance, watt = float(summary[KM]), float(summary[ENERGY])
            km += distance
            energy += watt
            toll += float(summary[TOLLED]) * req.toll_per_km
            estimated += float(summary[ESTIMATED])
            inventory -= energy_draw * watt
            inventory = np.maximum(0, inventory)
            arcs = self.network.arcs[leg.arcs]
            rise = arcs["grade"] * (arcs["dm"] * 0.0001)
            steps.append(
                {
                    "station": stop,
                    "profile": leg.mode,
                    "ascent_m": float(np.maximum(0, rise).sum()),
                    "descent_m": float(np.maximum(0, -rise).sum()),
                    "km": distance,
                    "kwh": watt,
                    "minutes": float(elapsed.mean()) - start,
                    "energy_confidence": chance,
                    "deviation_kwh_at_q": extra * self.driving.factor,
                    "target_kwh": leg.target,
                    "arrival_kwh": float(inventory.mean()),
                }
            )
        # Initial energy is valued on consumption, purchased energy at payment.
        initial_used = np.minimum(self.driving.home_stock, energy_draw * energy)
        initial = initial_used * req.home_price / AC_EFFICIENCY
        cash = initial + toll + paid
        total = cash + req.vot * elapsed
        mean = float(total.mean())
        penalty = 0.5 * float(total.std()) if req.mode == "averse" else 0.0
        ontime = standard_error = hits = None
        if req.deadline is not None:
            hits = int(np.count_nonzero(elapsed <= req.deadline))
            conditional = hits / req.samples
            ontime = success * conditional
            standard_error = success * math.sqrt(
                conditional * (1 - conditional) / req.samples
            )
        status = "ok"
        if req.max_stops is not None and len(legs) - 1 > req.max_stops:
            status = "stops"
        elif reserve_success + 1e-12 < req.reach:
            status = "range"
        elif req.mode == "deadline" and ontime < req.confidence:
            status = "late"
        p50, p90, p95 = map(float, np.percentile(elapsed, [50, 90, 95]))
        samples = evidence.pop("rows").values()
        evidence.update(
            observations=sum(r.samples for r in samples),
            newest_days=min((r.age_days for r in samples), default=None),
            oldest_bin_days=max((r.age_days for r in samples), default=None),
            coverage=min(1.0, evidence["km"] / km) if km else 0,
        )
        return Evaluation(
            legs,
            {
                "status": status,
                "km": km,
                "minutes": float(elapsed.mean()),
                "drive": float((elapsed - pause).mean()),
                "pause": float(pause.mean()),
                "p50": p50,
                "p90": p90,
                "p95": p95,
                "on_time": ontime,
                "on_time_hits": hits,
                "on_time_mc_se": standard_error,
                "reach": reserve_success,
                "arrival_probability": success,
                "stops": len(legs) - 1,
                "charge": float(charged.mean()),
                "kwh": energy,
                "initial_eur": float(initial.mean()),
                "purchased_remaining_kwh": float(
                    np.maximum(
                        0, inventory - (self.driving.home_stock - initial_used)
                    ).mean()
                ),
                "tolls_eur": toll,
                "charging_eur": float(paid.mean()),
                "euros": float(cash.mean()),
                "generalized": mean,
                "penalty": penalty,
                "score": mean + penalty,
                "assumed_limit_km": estimated,
                "traffic_evidence": evidence,
                "legs": steps,
            },
        )
