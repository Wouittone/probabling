from dataclasses import replace

import numpy as np
import pytest

from probabling.charging import CURVES
from probabling.continent.charge_gradient import Targets, activation
from probabling.continent.driving import Trip
from probabling.continent.search import Leg
from probabling.continent.simulate import Evaluation


@pytest.mark.parametrize("curve", CURVES.values())
def test_marginal_including_station_cap_and_knots(curve):
    f = curve.at(100, power_factor=0.83)
    x = f.x[1:-1]
    eps = 1e-7
    diff = (f.cumulative(x + eps) - f.cumulative(x - eps)) / (2 * eps)
    np.testing.assert_allclose(f.minutes_per_kwh(x), diff, rtol=2e-5)
    with pytest.raises(ValueError):
        f.minutes_per_kwh(1.1)


def example():
    from probabling.continent.stations import Station

    req = Trip(conditions=None, curve="model3", battery=20.0)
    a = Station("a", 1, 150.0, 0, 0, 0, "nacs", "", "")
    b = replace(a, name="b", node=2, kw=60.0)
    legs = tuple(
        Leg(site, t, "normal", np.array([], dtype=int), end)
        for site, t, end in [(None, 20.0, a), (a, 44.0, b), (b, 40.0, None)]
    )
    return req, Evaluation(
        legs,
        {"status": "ok", "legs": [{"kwh": e, "km": e * 5} for e in [12.0, 20.0, 30.0]]},
    )


def test_projected_solution_against_dense_sweep():
    problem = Targets(*example())
    solution = problem.solve()
    grid = np.linspace(problem.low[1], problem.high[1], 501)
    scores = [problem.cost(np.array([20.0, x, problem.low[2]]))[0] for x in grid]
    assert problem.cost(solution)[0] <= min(scores) + 0.01
    assert solution[0] == 20 and solution[2] == problem.low[2]
    for leg, low in zip(
        problem.proposal(solution, rounded=True), problem.low, strict=True
    ):
        assert low <= leg.target <= 75


@pytest.mark.parametrize("level", [42.0, 60.1, 74.9])
def test_gradient_through_carry_and_conditional_plug(level):
    problem = Targets(*example())
    x = np.array([20.0, level, 40.0])
    _, grad = problem.cost(x)
    for i in [1, 2]:
        d = np.eye(3)[i] * 1e-5
        finite = (problem.cost(x + d)[0] - problem.cost(x - d)[0]) / 2e-5
        assert grad[i] == pytest.approx(finite, abs=1e-6)


def test_coincident_visit_and_ineligible_plans():
    req, plan = example()
    assert activation([20.0, 20.0], [0, 0], 1, req)[0] == 0
    assert activation([20.0, 21.0], [0, 0], 1, req)[0] == 1
    with pytest.raises(ValueError):
        Targets(req, replace(plan, legs=plan.legs[:1]))
    plan.data["legs"][2]["kwh"] = 80.0
    with pytest.raises(ValueError):
        Targets(req, plan)
