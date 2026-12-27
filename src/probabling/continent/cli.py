"""Plan one EV trip on a compiled continental road graph."""

import argparse
import json
import math
from datetime import date
from pathlib import Path
from time import perf_counter

from ..charging import CURVES
from ..cli import point
from .clock import instant
from .driving import Trip
from .graph import Network
from .stations import AFDC_AC, COMPATIBLE
from .weather import Conditions, log_sd

CONDITION_OPTIONS = {
    "temperature_c": "ambient temperature in °C",
    "temperature_sd_c": "SD of ambient temperature in °C",
    "pack_warming_c": "effective pack temperature above ambient in °C",
    "pressure_kpa": "ambient pressure in kPa",
    "pressure_sd_kpa": "SD of air pressure in kPa",
    "wind_east_mps": "eastward wind in m/s (negative blows west)",
    "wind_north_mps": "northward wind in m/s (negative blows south)",
    "wind_sd_mps": "SD of each wind component in m/s",
    "rolling_relative_sd": "relative SD of effective rolling resistance",
    "power_relative_sd": "relative SD of charging power at fixed temperature before the station cap",
}


def parser():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument(
        "--landmarks", type=Path, help="directory with optional A* landmark tables"
    )
    p.add_argument(
        "--shortcuts",
        type=Path,
        help="directory with optional precomputed road weights",
    )
    p.add_argument(
        "--from",
        type=point,
        dest="origin",
        default=(37.7749, -122.4194),
        help="latitude,longitude",
    )
    p.add_argument(
        "--to", type=point, default=(34.0522, -118.2437), help="latitude,longitude"
    )
    p.add_argument(
        "--curve", choices=CURVES, default="id4", help="vehicle and DC power curve"
    )
    p.add_argument(
        "--plug",
        choices=sorted(set(COMPATIBLE.values())),
        help="override connector for compatible equipment",
    )
    p.add_argument(
        "--charger-kw",
        type=float,
        default=350,
        help="additional DC output ceiling in kW",
    )
    p.add_argument(
        "--ac-kw",
        type=float,
        help="allow Level 2 stops up to this onboard AC input in kW",
    )
    p.add_argument(
        "--ac-plug",
        choices=sorted(AFDC_AC.values()),
        help="override AC compatibility with --ac-kw (NACS AC for model3, otherwise J1772)",
    )
    p.add_argument(
        "--capacity", type=float, help="override usable profile capacity in kWh"
    )
    p.add_argument(
        "--eco-kmh",
        type=float,
        help="additional cruise ceiling for eco candidates only, in km/h",
    )
    p.add_argument(
        "--adaptive-speed",
        action="store_true",
        help="also optimize speed on individual road links and adjust charge targets",
    )
    p.add_argument(
        "--station-links",
        action="store_true",
        help="also compare direct road connections between alternative chargers",
    )
    p.add_argument(
        "--via-minutes",
        type=float,
        metavar="MINUTES",
        help="also try chargers adding up to this much nominal driving time individually",
    )
    p.add_argument(
        "--charge-step",
        type=int,
        metavar="PERCENT",
        help="optimize charge targets jointly at this SOC spacing in percentage points (1 to 100)",
    )
    p.add_argument(
        "--power-factor",
        type=float,
        default=1.0,
        help="multiplier on vehicle charge acceptance before station cap, e.g. 0.62 for a sensitivity run",
    )
    weather = p.add_argument_group("Driving and charging conditions")
    weather.add_argument(
        "--legacy-model",
        action="store_true",
        help="reproduce older benchmarks with nominal roads, shared consumption noise and a fixed power curve",
    )
    for option, description in CONDITION_OPTIONS.items():
        weather.add_argument(
            "--" + option.replace("_", "-"),
            type=float,
            default=argparse.SUPPRESS,
            help=f"{description} (default {getattr(Conditions, option):g})",
        )
    charge = p.add_mutually_exclusive_group()
    charge.add_argument(
        "--battery", type=float, help="initial usable kWh, otherwise 80%% of capacity"
    )
    charge.add_argument(
        "--soc", type=float, help="initial state of charge as a fraction"
    )
    p.add_argument(
        "--max-stops",
        type=int,
        help="charging stop limit, zero disables stops, omit for unrestricted",
    )
    departure = p.add_mutually_exclusive_group()
    departure.add_argument(
        "--depart", dest="departure", help="ISO 8601 departure with offset or Z"
    )
    departure.add_argument(
        "--departure-hour",
        type=float,
        default=12,
        help="departure hour on a 24-hour clock",
    )
    p.add_argument(
        "--risk",
        dest="mode",
        choices=["neutral", "averse", "deadline"],
        default="neutral",
    )
    value = p.add_mutually_exclusive_group()
    value.add_argument(
        "--vot", type=float, default=0.8, help="value of time in EUR/min"
    )
    value.add_argument("--professional", action="store_true", help="use 2 EUR/min")
    deadline = p.add_mutually_exclusive_group()
    deadline.add_argument(
        "--arrive-by", help="ISO 8601 deadline with offset or Z, requires --depart"
    )
    deadline.add_argument("--deadline", type=float, help="minutes from departure")
    p.add_argument(
        "--confidence",
        type=float,
        default=0.95,
        help="minimum on-time probability in deadline mode",
    )
    p.add_argument(
        "--deadline-validation",
        type=float,
        help="confidence level for a simultaneous lower bound from independent simulations in deadline mode",
    )
    p.add_argument(
        "--reach", type=float, default=0.999, help="minimum energy reliability"
    )
    p.add_argument(
        "--reach-margin-se",
        type=float,
        default=0.0,
        help="subtract this many Monte Carlo standard errors before checking joint reach",
    )
    residual = p.add_mutually_exclusive_group()
    residual.add_argument(
        "--energy-sigma",
        type=float,
        default=Trip.energy_sigma,
        help="log SD of residual consumption after accounting for road conditions",
    )
    residual.add_argument(
        "--energy-relative-sd",
        type=float,
        help="SD / mean of residual consumption at fixed conditions, e.g. 0.08 for 8%%",
    )
    for option, unit in {
        "home_price": "EUR per grid kWh at home",
        "public_price": "EUR per public kWh at the connector",
        "session_fee": "EUR per paid session",
        "toll_per_km": "EUR per tagged toll km",
        "queue": "mean wait in minutes",
        "connect": "fixed minutes per plug-in",
        "traffic_scale": "multiplier on modeled congestion delay",
        "consumption_factor": "scale mean battery use including access and deviation",
        "hvac_kw": "extra cabin heating or cooling kW over nominal driving and station access time",
    }.items():
        p.add_argument(
            "--" + option.replace("_", "-"),
            type=float,
            default=getattr(Trip, option),
            help=unit,
        )
    p.add_argument(
        "--deviation-km", type=float, help="flexible fallback distance allowance"
    )
    p.add_argument(
        "--deviation-minutes", type=float, help="flexible fallback time allowance"
    )
    p.add_argument(
        "--deviation-euros",
        type=float,
        help="optional flexible fallback cost allowance",
    )
    p.add_argument(
        "--unavailable", action="append", default=[], help="omit a site ID, repeatable"
    )
    p.add_argument(
        "--incident",
        type=Path,
        help="missed-stop JSON. Use current coordinates for --from",
    )
    p.add_argument(
        "--samples", type=int, default=4096, help="Monte Carlo scenario count"
    )
    p.add_argument("--seed", type=int, default=42)
    p.add_argument(
        "--json",
        type=Path,
        help="write structured plans, road paths and baseline metrics",
    )
    p.add_argument("--aggregates", type=Path, help="local device histogram JSON")
    p.add_argument(
        "--as-of",
        type=date.fromisoformat,
        help="reference date for local data age, YYYY-MM-DD",
    )
    p.add_argument(
        "--html", type=Path, help="write an offline interactive route report on success"
    )
    p.add_argument(
        "--flat",
        dest="use_terrain",
        action="store_false",
        help="ignore terrain for sensitivity comparison",
    )
    return p


def request(args):
    opts = vars(args).copy()
    for key in (
        "origin",
        "to",
        "graph",
        "landmarks",
        "shortcuts",
        "incident",
        "json",
        "aggregates",
        "as_of",
        "html",
    ):
        del opts[key]
    arrival = opts.pop("arrive_by")
    if arrival:
        if not args.departure:
            raise ValueError("--arrive-by needs --depart")
        opts["deadline"] = (
            instant(arrival) - instant(args.departure)
        ).total_seconds() / 60
    if opts.pop("professional"):
        opts["vot"] = 2.0
    relative_sd = opts.pop("energy_relative_sd")
    if relative_sd is not None:
        opts["energy_sigma"] = log_sd(relative_sd)
    soc = opts.pop("soc")
    if soc is not None:
        cap = (
            args.capacity
            if args.capacity is not None
            else CURVES[args.curve].usable_kwh
        )
        opts["battery"] = soc * cap
    if (args.deviation_km is None) != (args.deviation_minutes is None):
        raise ValueError("Provide both --deviation-km and --deviation-minutes")
    opts["deviation_km"] = args.deviation_km or 0
    opts["unavailable"] = tuple(opts["unavailable"])
    conditions = {k: opts.pop(k) for k in CONDITION_OPTIONS if k in opts}
    if opts.pop("legacy_model"):
        opts["conditions"] = None
        if conditions:
            raise ValueError("Weather parameters require the probabilistic model")
    else:
        opts["conditions"] = Conditions(**conditions)
    return Trip(**opts)


def describe_charge(stop):
    """Keep the per-session amount distinct from the mean across all trips."""
    probability = stop["probability_of_charging"]
    if not probability:
        return "no plug-in in sampled trips"
    if probability == 1:
        return f"+{stop['added_kwh']:.1f} kWh • {stop['minutes']:.1f} min"
    return (
        f"plug in on {probability:.2%} of sampled trips • "
        f"+{stop['added_kwh'] / probability:.1f} kWh in "
        f"{stop['minutes'] / probability:.1f} min when needed"
    )


def distance_context(plan, fastest):
    """Compare distances without implying the driving reference is feasible."""
    extra = plan["km"] - fastest["km"]
    if extra < 0.05:
        return ""
    text = f"{extra:,.1f} km longer than the {fastest['km']:,.1f} km driving-only reference."
    if fastest["status"] == "range":
        text += " The reference exceeds the modeled range."
    if fastest["km"] and extra >= fastest["km"]:
        text += " Check for gaps in charger coverage before considering this detour."
    return text


def show(result, seconds):
    req = result.request
    inputs = req.connector.upper()
    if req.ac_connector:
        inputs += f" + {req.ac_connector.upper()} at up to {req.ac_kw:g} kW"
    if req.eco_kmh is not None:
        inputs += f" · eco target capped at {req.eco_kmh:g} km/h"
    if req.adaptive_speed:
        inputs += " · per-link speed optimization"
    if req.station_links:
        inputs += " · direct charger connections"
    if req.via_minutes is not None:
        inputs += f" · extra station search within {req.via_minutes:g} min per site"
    if req.charge_step is not None:
        inputs += f" · joint charging on a {req.charge_step}% grid"
    print(
        f"{CURVES[req.curve].name} · {inputs} · {req.battery:.1f}/{req.capacity:g} kWh · {req.mode} · €{req.vot:.2f}/min"
    )
    print(f"{result.status} in {seconds:.3f} s on a loaded graph")
    if req.conditions:
        c = req.conditions
        energy_sd = math.sqrt(math.expm1(req.energy_sigma**2))
        print(
            f"Assumed air temperature {c.temperature_c:g} ± {c.temperature_sd_c:g} °C • "
            f"wind component SD {c.wind_sd_mps:g} m/s • "
            f"residual energy SD {energy_sd:.2%} at fixed road conditions • "
            f"charging power SD {c.power_relative_sd:.1%} at fixed temperature before the cap"
        )
    if req.hvac_kw:
        print(
            f"Cabin load of {req.hvac_kw:g} kW during nominal driving, including station access."
        )
    if result.alternatives or result.baselines:
        print(
            "Plan                km     min     p95  stops   cash €   E[G] €  score €    reach  on time  status"
        )

    def row(name, ev):
        if ev is None:
            print(f"{name:<16}  no candidate")
            return
        p = "—" if ev["on_time"] is None else f"{ev['on_time']:.3%}"
        print(
            f"{name:<16} {ev['km']:6.1f} {ev['minutes']:7.1f} {ev['p95']:7.1f} {ev['stops']:6}"
            f" {ev['euros']:8.2f} {ev['generalized']:8.2f} {ev['score']:8.2f} {ev['reach']:8.3%} {p:>8}  {ev['status']}"
        )

    for name, ev in result.baselines.items():
        row(name, ev)
    for i, ev in enumerate(result.alternatives):
        row("ABC"[i], ev)
    if validation := result.diagnostics.get("deadline_validation"):
        print(
            f"Independent deadline check with {validation['samples']:,} new draws per plan. "
            f"{validation['passed']} of {validation['candidates']} plans cleared the "
            f"{req.confidence:.3%} on-time requirement at {validation['level']:.2%} "
            "simultaneous confidence."
        )
        for letter, item in zip("ABC", result.alternatives):
            check = item["deadline_check"]
            print(
                f"  {letter} • replay {check['estimate']:.3%} • lower bound {check['lower']:.3%}"
            )
        if not validation["passed"]:
            print(
                f"Best lower bound {validation['best_lower']:.3%}. "
                "The simulations could not confirm the requested probability."
            )
        print("These bounds cover Monte Carlo sampling error only.")
    if result.alternatives:
        from .planner import explain

        winner = result.alternatives[0]
        comparison = distance_context(winner, result.baselines["fastest_road"])
        if comparison:
            print(f"A is {comparison}")
        if "deviation" in winner.data:
            extra = winner["deviation"]
            print(
                f"Replacing {result.diagnostics['replaces']}. Deviation used "
                f"{extra['added_km']:.2f} km, {extra['added_minutes']:.1f} min "
                f"and €{extra['added_euros']:.2f}."
            )
        print(
            f"A includes {winner['drive']:.1f} min driving and {winner['pause']:.1f} min for charging and waiting."
        )
        if req.conditions:
            print(
                f"Mean ± 1 SD • trip {winner['minutes']:.1f} ± {winner['minutes_sd']:.1f} min • "
                f"energy {winner['kwh']:.1f} ± {winner['kwh_sd']:.1f} kWh • "
                f"breaks {winner['pause']:.1f} ± {winner['pause_sd']:.1f} min"
            )
            if winner["reach_mc_se"] is not None:
                print(
                    f"Trip reach {winner['reach']:.4%} • simulation SE "
                    f"{100 * winner['reach_mc_se']:.4f} percentage points"
                )
            if req.reach_margin_se:
                print(
                    f"After {req.reach_margin_se:g} SE sampling margin "
                    f"{winner['reach_after_margin']:.4%} • target {req.reach:.4%}"
                )
        for i, leg in enumerate(winner["legs"], 1):
            s = leg["station"]
            if s:
                print(
                    f"  {s['id']} • {s['connector'].upper()} {s['kw']:g} kW • target {s['target_kwh'] / req.capacity:.1%} • {describe_charge(s)}"
                )
                if req.conditions:
                    print(
                        f"    Power at 50% SOC {s['power_50_kw']:.1f} ± {s['power_50_kw_sd']:.1f} kW • "
                        f"break {s['minutes']:.1f} ± {s['minutes_sd']:.1f} min including skipped plug-ins"
                    )
                    if s["session_kw"] is not None:
                        print(
                            f"    Mean power during plug-ins {s['session_kw']:.2f} ± {s['session_kw_sd']:.2f} kW"
                        )
            if req.conditions:
                print(
                    f"  Leg {i} • {leg['kwh']:.2f} ± {leg['kwh_sd']:.2f} kWh • "
                    f"{leg['minutes']:.1f} ± {leg['minutes_sd']:.1f} min • "
                    f"conditional reach {leg['energy_confidence']:.4%}"
                )
                budget = leg["energy_budget"]
                if budget["floor_margin_sd"] is not None:
                    allowance = (
                        " including diversion" if budget["allowance_mean_kwh"] else ""
                    )
                    print(
                        f"    Departure {leg['target_kwh']:.2f} kWh "
                        f"({budget['floor_margin_sd']:.2f} SD above mean{allowance}) • "
                        f"this leg alone at {req.reach:.3%} needs "
                        f"{budget['standalone_required_kwh']:.2f} kWh "
                        f"({budget['standalone_required_sd']:.2f} SD)"
                    )
        for i, item in enumerate(result.alternatives[1:]):
            print(f"{'BC'[i]} vs A • {explain(item, winner)}")
    elif result.status == "alert":
        print(f"Alert. No automatic reroute. {result.diagnostics['reason']}")
    else:
        print(
            "No feasible plan found within this search. Constraints were kept unchanged."
        )
    print(
        "Research only. Stale traffic prior, assumed limits and unverified charger availability."
    )
    print(
        "Roads © OpenStreetMap contributors • Stations from AFDC, Open Charge Map and OSM"
    )


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    try:
        req = request(args)
        from .planner import Planner
        from .recovery import Incident, recover

        n = Network(args.graph, landmarks=args.landmarks, shortcuts=args.shortcuts)
        observations = None
        if args.aggregates:
            from .aggregates import Observations

            observations = Observations(
                n, json.loads(args.aggregates.read_text()), args.as_of or date.today()
            )
        planner = Planner(n, observations=observations)
        tick = perf_counter()
        if args.incident:
            try:
                incident = Incident(**json.loads(args.incident.read_text()))
            except TypeError as exc:
                raise ValueError(f"Invalid incident file. {exc}") from exc
            current, first = n.snap(args.origin)
            end, last = n.snap(args.to)
            result = recover(planner, current, end, req, incident)
            result.diagnostics["snap_m"] = [first, last]
        else:
            result = planner.plan(args.origin, args.to, req)
        if n.shortcuts:
            result.diagnostics["shortcut_queries"] = n.shortcuts.queries
        show(result, perf_counter() - tick)
        if args.html and result.alternatives:
            from .report import render

            render(n, result, args.html)
            print(args.html)
        if args.json:
            out = result.as_dict(n)
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(
                json.dumps(out, allow_nan=False, ensure_ascii=False) + "\n"
            )
            print(args.json)
    except ImportError as exc:
        p.error(
            f"{exc}. Use uv run --group continent and build the native road engine."
        )
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    return 0 if result.alternatives else 2
