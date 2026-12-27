"""Audit the recorded station alternatives and paired Leaf trips offline."""

import gzip
import json
import math
from pathlib import Path

import pytest

ROOT = Path("benchmarks/north-america/cruise")


def load(name):
    return json.loads((ROOT / (name + ".json")).read_bytes())


@pytest.mark.parametrize("tag,count,misses", [("az", 11, 0), ("ok", 29, 6)])
def test_every_eligible_waypoint_has_an_independent_reach_estimate(tag, count, misses):
    case = load(tag)
    req = case["request"]
    assert req["curve"] == "leaf" and req["capacity"] == 36
    assert req["battery"] == 28.8 and req["max_stops"] == 2
    assert req["reach"] == 0.999 and req["deviation_km"] == 0
    assert req["samples"] == 4096 and req["conditions"]["power_relative_sd"] == 0.03
    assert len(case["sites"]) == count
    for s in case["sites"].values():
        assert s["hours"] == "24 hours daily" and s["plug"] == "chademo"
        assert s["verified"] and s["detour_minutes"] <= case["allowance_minutes"]
    assert case["directed_paths"] == count * (count + 1) + 1
    assert set(case["speeds"]) == {"60", "65", "70", "75"}
    failed = 0
    for mph, speed in case["speeds"].items():
        assert speed["speed"]["max_ceiling_mph"] <= int(mph) + 1e-8
        assert speed["replay_seed"] != req["seed"] and speed["replay_samples"] == 32768
        run = speed["replay"]
        assert run["status"] == "ok" and run["reach"] >= req["reach"]
        assert run["minutes"] == pytest.approx(run["drive"] + run["pause"])
        assert run["minutes_sd"] ** 2 == pytest.approx(
            run["drive_sd"] ** 2
            + run["pause_sd"] ** 2
            + 2 * run["drive_pause_cov_min2"]
        )
        assert run["score"] == pytest.approx(run["euros"] + req["vot"] * run["minutes"])
        assert run["stops"] == (1 if mph == "60" else 2)
        assert speed["evaluations"] >= speed["feasible_sequences"] > 0
        prefix, previous, visited = 1.0, "start", set()
        for d, leg in zip(speed["decisions"], run["legs"], strict=True):
            assert d["from"] == previous
            if previous != "start":
                visited.add(previous)
                station = leg["station"]
                assert station["id"] == previous
                assert 0 < station["power_50_kw_sd"] < 0.05 * station["power_50_kw"]
                assert 0 < station["session_kw"] <= station["kw"]
            options = d["options"]
            expected = {"end"}
            if len(visited) < req["max_stops"]:
                expected.update(case["sites"].keys() - visited)
            assert len(options) == len(expected)
            assert {o["id"] for o in options} == expected
            (chosen,) = [o for o in options if o["chosen"]]
            assert chosen["reason"] == "selected"
            assert chosen["departure_pct"] == d["target_pct"]
            assert chosen["plan_reach"] == run["reach"]
            assert chosen["reach"] == pytest.approx(leg["energy_confidence"])
            assert chosen["kwh_sd"] == leg["kwh_sd"]
            for o in options:
                assert 0 <= o["reach"] <= 1 and o["reach_mc_se"] >= 0
                assert 0 <= o["full_reach"] <= 1
                assert o["cumulative_reach"] == pytest.approx(prefix * o["reach"])
                assert o["margin_sd"] == pytest.approx(
                    (leg["target_kwh"] - o["kwh"]) / o["kwh_sd"]
                )
                assert o["required_pct"] == math.ceil(
                    100 * o["required_kwh"] / req["capacity"]
                )
                if "plan_reach" in o:
                    assert o["search_score"] >= speed["search"]["score"]
                    assert o["search_reach"] + 1e-12 >= req["reach"]
                    assert o["stops"] == len(o["itinerary"]) <= req["max_stops"]
                    assert (o["replay_status"] == "ok") == (
                        o["plan_reach"] >= req["reach"]
                    )
                    failed += o["replay_status"] == "range"
                else:
                    assert o["reason"] in {"insufficient_range", "no_feasible_finish"}
            previous = chosen["id"]
            prefix *= chosen["reach"]
        assert previous == "end" and prefix == pytest.approx(run["reach"])
    assert failed == misses


@pytest.mark.parametrize(
    "tag,mph,saved,sd,first,second",
    [
        ("az", "70", 24.43, 3.16, "afdc-322314", "afdc-228612"),
        ("ok", "75", 15.58, 3.79, "afdc-190413", "afdc-156531"),
    ],
)
def test_one_fewer_visit_wins_on_paired_draws(tag, mph, saved, sd, first, second):
    case = load(tag)
    fast, slow = (case["speeds"][key] for key in (mph, "60"))
    assert [l["station"]["id"] for l in fast["replay"]["legs"][1:]] == [first, second]
    assert slow["replay"]["legs"][1]["station"]["id"] == second
    direct = [
        next(o for o in r["decisions"][0]["options"] if o["id"] == second)
        for r in (fast, slow)
    ]
    assert direct[0]["km"] == direct[1]["km"]
    assert direct[0]["margin_sd"] < 2 and 4 < direct[1]["margin_sd"]
    assert direct[0]["reach"] < case["request"]["reach"] < direct[1]["reach"]
    assert direct[0]["required_pct"] > 80 > direct[1]["required_pct"]
    pair = case["paired_vs_60"][mph]
    assert pair["minutes_saved"] == pytest.approx(saved, abs=0.005)
    assert pair["minutes_saved_sd"] == pytest.approx(sd, abs=0.005)
    assert 0 < pair["p05"] < pair["p50"] < pair["p95"]
    assert 0.998 < pair["probability_faster"] <= 1
    assert pair["both_finish"] <= min(r["replay"]["reach"] for r in (fast, slow))
    assert pair["slow_same_visits_and_targets"]["minutes"] > fast["replay"]["minutes"]
    assert pair["slow_same_visits_reoptimized"]["minutes"] > slow["replay"]["minutes"]
    assert (
        pair["slow_same_visits_reoptimized"]["stops"][0]["probability_of_charging"]
        < 0.001
    )


@pytest.mark.parametrize("tag", ["az", "ok"])
def test_temperature_and_residual_power_have_distinct_effects(tag):
    case, variants = load(tag), load(tag + "-sensitivity")
    for mph in (str(case["compare_mph"]), "60"):
        base = case["speeds"][mph]["replay"]
        for name in ("cold", "warm", "legacy", "sd_1", "sd_5"):
            assert variants[name]["speeds"][mph]["status"] == "ok"
        low, high = (variants[key]["speeds"][mph] for key in ("sd_1", "sd_5"))
        assert low["reach"] == base["reach"] == high["reach"]
        assert abs(high["minutes"] - low["minutes"]) < 0.2
        for a, l, b in zip(low["stops"], base["legs"][1:], high["stops"], strict=True):
            assert a["id"] == l["station"]["id"] == b["id"]
            assert (
                a["power_50_kw_sd"]
                < l["station"]["power_50_kw_sd"]
                < b["power_50_kw_sd"]
            )
        assert (
            variants["cold"]["speeds"][mph]["pause"]
            > base["pause"]
            > variants["warm"]["speeds"][mph]["pause"]
        )
    assert len(variants["cold"]["speeds"]["60"]["stops"]) == (2 if tag == "az" else 1)


def test_whole_percent_reach_curves_match_all_decisions():
    curves = json.loads(gzip.decompress((ROOT / "sweep.json.gz").read_bytes()))
    count = 0
    for tag in ("az", "ok"):
        case = load(tag)
        for mph, speed in case["speeds"].items():
            for d in speed["decisions"]:
                data = curves[tag][mph][d["from"]]
                for o in d["options"]:
                    values = data[o["id"]]
                    assert len(values) == 101 and sorted(values) == values
                    assert 0 <= values[0] <= values[100] <= 1
                    assert values[int(d["target_pct"])] == pytest.approx(
                        o["reach"], abs=1e-10
                    )
                    if d["from"] == "start":
                        assert values[0] == 0
                        assert values[-1] == pytest.approx(o["full_reach"], abs=1e-10)
                        required = next(
                            (
                                p
                                for p, v in enumerate(values)
                                if v >= case["request"]["reach"]
                            ),
                            None,
                        )
                        assert required == (
                            o["required_pct"] if o["required_pct"] <= 100 else None
                        )
                    count += 1
    assert count == 334
    # Lowering a departure target cannot throw away carried energy.
    assert curves["az"]["60"]["afdc-228612"]["afdc-127226"][0] > 0.99
