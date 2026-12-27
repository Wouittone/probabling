"""Common-scenario evaluation for complete plans, including stop decisions."""

import itertools
import math
import zlib
from dataclasses import dataclass, replace

import numpy as np
from scipy.special import betaincinv, ndtr, ndtri

from ..charging import EFFICIENCY
from ..model import reliability
from .aggregates import STALE_DAYS
from .calibration import model
from .clock import Clock
from .driving import AC_EFFICIENCY, BASE, DELAY, ENERGY, ESTIMATED, KM, TOLLED
from .energy import (
    Inventory,
    cdf,
    conditional_se,
    joint_floors,
    leg_budget,
    moments,
    screened_reach,
    standard_error,
)
from .graph import cost
from .weather import Weather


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


class Distributions:
    """Summarize draws conditional on completion, retaining correlations."""

    def __init__(self, completion):
        self.weights = None
        if np.ndim(completion) and np.any(completion):
            self.weights = completion / completion.sum()

    def mean(self, values):
        return float(values.mean() if self.weights is None else self.weights @ values)

    def sd(self, values):
        if self.weights is None:
            return float(values.std())
        return math.sqrt(self.mean((values - self.mean(values)) ** 2))

    def percentiles(self, values):
        if self.weights is None:
            return np.percentile(values, [50, 90, 95])
        return np.percentile(
            values, [50, 90, 95], weights=self.weights, method="inverted_cdf"
        )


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
        self.weather = None
        if self.req.conditions:
            self.weather = Weather(network, driving, validation=validation)
            self.completion_draw = rng.random(n)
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
                    hits,
                    req.samples,
                    1.0 if self.weather else check["arrival_probability"],
                    alpha,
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

    def exposure(self, leg):
        """Conditional mean kWh and unused diversion allowance for a leg."""
        length = int(self.network.arcs["dm"][leg.arcs].sum()) / 10000
        length += sum(s.meters for s in (leg.station, leg.destination) if s) / 1000
        extra = self.driving.reserve(length, first=leg.station is None)
        return self.weather.demand(leg), extra

    def adjust_targets(self, legs):
        """Adapt nominal search proposals to the request's joint energy risk."""
        if not self.weather or len(legs) <= 1:
            return legs
        exposures = [demand + extra for demand, extra in map(self.exposure, legs)]
        amounts = joint_floors(
            exposures,
            [leg.target for leg in legs],
            self.req.capacity,
            self.sigma,
            self.req.reach,
            margin_se=self.req.reach_margin_se,
        )
        return tuple(
            replace(leg, target=target) if target != leg.target else leg
            for leg, target in zip(legs, amounts, strict=True)
        )

    def _prefixes(self, legs):
        state = Inventory()
        prefix = 1.0
        for leg in legs:
            demand, extra = self.exposure(leg)
            state = state.advance(leg.target, demand, extra)
            current = cdf(state.safe, self.sigma)
            yield state, demand, extra, prefix, current
            prefix = current

    def describe_energy(self, ev):
        """Solve marginal energy quantiles only for the displayed alternatives."""
        for leg, step, row in zip(
            ev.legs, ev["legs"], self._prefixes(ev.legs), strict=True
        ):
            _, demand, extra, previous, current = row
            step["energy_budget"] = leg_budget(
                demand, extra, leg.target, self.sigma, self.req.reach
            )
            step["reach_mc_se"] = conditional_se(previous, current)
            step["cumulative_reach"] = float(np.mean(current))

    def _weather_reliability(self, legs):
        chances = []
        prefix = 1.0
        for state, demand, extra, _, current in self._prefixes(legs):
            reach = float(np.mean(current))
            conditional = reach / prefix if prefix else 0.0
            chances.append((conditional, extra, demand))
            prefix = reach
        return cdf(state.arrival, self.sigma), current, chances

    def _reliability(self, legs):
        if self.weather:
            return self._weather_reliability(legs)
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
            chances.append((chance, extra, None))
        return success, reserve_success, chances

    def paired_minutes(self, legs, other, other_legs):
        """Distribution of this ETA minus the other ETA when both can finish."""
        if (
            not self.weather
            or self.req != other.req
            or self.network is not other.network
            or self.validation != other.validation
            or self.observations is not other.observations
        ):
            raise ValueError(
                "Both routes must use the same weather, traffic and random streams"
            )
        # Each energy success event is a lower interval on the same latent
        # quantile, so their intersection ends at the smaller CDF. Draw the
        # *same* residual in both runs and weight weather by joint success.
        joint = np.minimum(
            self._weather_reliability(legs)[0],
            other._weather_reliability(other_legs)[0],
        )
        if not joint.any():
            raise ValueError("These routes have no common completed scenarios")
        stats = Distributions(joint)
        first = self._run(legs, paired=joint)
        second = other._run(other_legs, paired=joint)
        delta = first - second
        low, middle, high = np.percentile(
            delta, [5, 50, 95], weights=stats.weights, method="inverted_cdf"
        )
        return {
            "both_finish": float(joint.mean()),
            "minutes_saved": stats.mean(delta),
            "minutes_saved_sd": stats.sd(delta),
            "p05": float(low),
            "p50": float(middle),
            "p95": float(high),
            "probability_faster": min(1.0, stats.mean(delta > 0)),
            "eta_cov_min2": stats.mean(
                (first - stats.mean(first)) * (second - stats.mean(second))
            ),
        }

    def run(self, legs):
        return self._run(legs)

    def _run(self, legs, *, paired=None):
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
        completion, safe, chances = self._reliability(legs)
        success, reserve_success = float(np.mean(completion)), float(np.mean(safe))
        # Sample the residual conditional on arrival in each weather state.
        # Weight by that state's probability of completion for time and cost.
        if paired is not None:
            completion = paired
        stats = Distributions(completion)
        if self.weather or 0 < success < 1:
            energy_draw = np.exp(
                self.sigma * ndtri(self.quantiles * completion) - self.sigma**2 / 2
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
        visits = {}
        for leg, (chance, extra, demand) in zip(legs, chances, strict=True):
            s = leg.station
            stop = None
            if s:
                target = np.maximum(inventory, leg.target)
                kwh = target - inventory
                plugs = kwh > 1e-8
                visit = visits.get(s.name, 0)
                visits[s.name] = visit + 1
                charger = (
                    self.weather.session(s, visit) if self.weather else req.charging(s)
                )
                net_minutes = charger.minutes(inventory, target, req.capacity)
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
                    "input_kwh": stats.mean(kwh) / req.efficiency(s),
                    "estimated_kw": s.estimated,
                    "verified": s.verified,
                    "access_m": s.meters,
                    "arrival_min": stats.mean(elapsed),
                    "arrival_kwh": stats.mean(inventory),
                    "target_kwh": leg.target,
                    "added_kwh": stats.mean(kwh),
                    "minutes": stats.mean(stop_time),
                    "plug_minutes": stats.mean(net_minutes),
                    "probability_of_charging": 1.0
                    if plugs.all()
                    else min(1.0, stats.mean(plugs)),
                }
                if self.weather:
                    power = charger.power_kw(0.5) * EFFICIENCY / req.efficiency(s)
                    # Average connector kW is meaningful only during a plug-in.
                    average = np.divide(
                        60 * kwh / req.efficiency(s),
                        net_minutes,
                        out=np.zeros_like(kwh),
                        where=plugs,
                    )
                    active = completion * plugs
                    sessions = Distributions(active)
                    stop.update(
                        power_50_kw=float(power.mean()),
                        power_50_kw_sd=float(power.std()),
                        session_kw=sessions.mean(average) if active.any() else None,
                        session_kw_sd=sessions.sd(average) if active.any() else None,
                        arrival_min_sd=stats.sd(elapsed),
                        arrival_kwh_sd=stats.sd(inventory),
                        added_kwh_sd=stats.sd(kwh),
                        minutes_sd=stats.sd(stop_time),
                        plug_minutes_sd=stats.sd(net_minutes),
                        wait_minutes_sd=stats.sd(stop_time - net_minutes),
                    )
                charged += kwh
                paid += (
                    plugs * req.session_fee + kwh * req.public_price / req.efficiency(s)
                )
                pause += stop_time
                elapsed += stop_time
                inventory = target
            start = elapsed.copy() if self.weather else stats.mean(elapsed)
            summary = self._travel(leg, elapsed, evidence)
            distance, watt = float(summary[KM]), float(summary[ENERGY])
            if self.weather:
                watt = demand
            km += distance
            energy = energy + watt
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
                    "kwh": float(np.mean(watt)),
                    "minutes": stats.mean(elapsed - start)
                    if self.weather
                    else stats.mean(elapsed) - start,
                    "energy_confidence": chance,
                    "deviation_kwh_at_q": extra * self.driving.factor,
                    "target_kwh": leg.target,
                    "arrival_kwh": stats.mean(inventory),
                }
            )
            if self.weather:
                steps[-1].update(
                    minutes_sd=stats.sd(elapsed - start),
                    kwh_sd=moments(watt, self.sigma)[1],
                    arrival_kwh_sd=stats.sd(inventory),
                )
        if paired is not None:
            return elapsed
        # Initial energy is valued on consumption, purchased energy at payment.
        initial_used = np.minimum(self.driving.home_stock, energy_draw * energy)
        initial = initial_used * req.home_price / AC_EFFICIENCY
        cash = initial + toll + paid
        total = cash + req.vot * elapsed
        mean = stats.mean(total)
        penalty = 0.5 * stats.sd(total) if req.mode == "averse" else 0.0
        ontime = ontime_se = hits = None
        if req.deadline is not None and self.weather:
            # Conditional integration reduces variance. For the independent
            # binomial bound count joint successes with separate uniforms.
            timely = elapsed <= req.deadline
            contributions = completion * timely
            ontime = float(contributions.mean())
            ontime_se = standard_error(contributions)
            hits = int(np.count_nonzero(timely & (self.completion_draw < completion)))
        elif req.deadline is not None:
            hits = int(np.count_nonzero(elapsed <= req.deadline))
            conditional = hits / req.samples
            ontime = success * conditional
            ontime_se = success * math.sqrt(
                conditional * (1 - conditional) / req.samples
            )
        threshold_value = (
            screened_reach(safe, req.reach_margin_se)
            if req.reach_margin_se
            else reserve_success
        )
        status = "ok"
        if req.max_stops is not None and len(legs) - 1 > req.max_stops:
            status = "stops"
        elif threshold_value + 1e-12 < req.reach:
            status = "range"
        elif req.mode == "deadline" and ontime < req.confidence:
            status = "late"
        p50, p90, p95 = map(float, stats.percentiles(elapsed))
        samples = evidence.pop("rows").values()
        evidence.update(
            observations=sum(r.samples for r in samples),
            newest_days=min((r.age_days for r in samples), default=None),
            oldest_bin_days=max((r.age_days for r in samples), default=None),
            coverage=min(1.0, evidence["km"] / km) if km else 0,
        )
        uncertainty = {}
        if self.weather:
            drive = elapsed - pause
            uncertainty.update(
                minutes_sd=stats.sd(elapsed),
                drive_sd=stats.sd(drive),
                pause_sd=stats.sd(pause),
                drive_pause_cov_min2=stats.mean(
                    (drive - stats.mean(drive)) * (pause - stats.mean(pause))
                ),
                charge_sd=stats.sd(charged),
                kwh_sd=moments(energy, self.sigma)[1],
                euros_sd=stats.sd(cash),
                generalized_sd=stats.sd(total),
                reach_mc_se=standard_error(safe),
            )
            if req.reach_margin_se:
                uncertainty["reach_after_margin"] = threshold_value
        return Evaluation(
            legs,
            {
                "status": status,
                "km": km,
                "minutes": stats.mean(elapsed),
                "drive": stats.mean(elapsed - pause),
                "pause": stats.mean(pause),
                "p50": p50,
                "p90": p90,
                "p95": p95,
                "on_time": ontime,
                "on_time_hits": hits,
                "on_time_mc_se": ontime_se,
                "reach": reserve_success,
                "arrival_probability": success,
                "stops": len(legs) - 1,
                "charge": stats.mean(charged),
                "kwh": float(np.mean(energy)),
                "initial_eur": stats.mean(initial),
                "purchased_remaining_kwh": stats.mean(
                    np.maximum(0, inventory - (self.driving.home_stock - initial_used))
                ),
                "tolls_eur": toll,
                "charging_eur": stats.mean(paid),
                "euros": stats.mean(cash),
                "generalized": mean,
                "penalty": penalty,
                "score": mean + penalty,
                "assumed_limit_km": estimated,
                "traffic_evidence": evidence,
                "legs": steps,
                **uncertainty,
            },
        )
