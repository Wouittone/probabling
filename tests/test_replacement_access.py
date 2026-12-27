"""Directed alternatives, alias filtering and first-leg energy checks."""

import runpy
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import ARC
from probabling.continent.stations import Station


@pytest.fixture
def survey():
    pytest.importorskip("scipy")
    return runpy.run_path("scripts/continent/replacement_access.py")


def site(node, plug="ccs", meters=0):
    return Station(str(node), node, 11, meters, 0, node * 0.0011, plug, "", "US")


class Network:
    # Each junction has one inbound road from 0. The return is disconnected.
    coords = np.array([[0, x * 11000] for x in range(7)], dtype=np.int32)

    def __init__(self):
        self.arcs = np.array(
            [
                (n, dm, n, 0, 60, 0, 0)
                for n, dm in enumerate([5000, 12000, 11500, 200000, 9000, 11500], 1)
            ],
            dtype=ARC,
        )
        self.searched = []

    def route(self, origin, node, table, *, limit):
        self.searched.append((origin, node))
        ids = np.array([node - 1] if origin == 0 else [], dtype=np.uint32)
        return SimpleNamespace(
            weight=self.arcs["dm"][ids[0]] / 10000 if origin == 0 else np.inf, arcs=ids
        )

    def approaches(self, origin, sites, table, limit):
        if origin:
            return {}
        return {node: [node - 1] for node in sites}

    def check_path(self, origin, node, ids):
        assert origin == 0 and list(ids) == [node - 1]


def test_shortest_directed_driveway_distance_with_aliases_and_ties(survey):
    net = Network()
    dc = [
        site(0),
        replace(site(1), lon=0.0005),  # alias near failed coordinates
        site(2, meters=20),
        site(6, meters=50),
        site(3, meters=50),
        site(4),
    ]
    ac = [site(0, "j1772"), site(5, "j1772"), site(2, "j1772")]
    inventory = survey["Inventory"](net, dc, ac)
    result = dict(inventory.replacements(dc[0], "j1772", True))
    # Node 2 loses once we count the driveway. Nodes 3 and 6 tie.
    assert result["dc"].key == (12000, 3)
    assert result["mixed"].key == (9000, 5)
    assert len(net.searched) == len(set(net.searched))
    assert (0, 1) not in net.searched and (0, 0) not in net.searched
    assert not any(dict(inventory.replacements(dc[2], "j1772", True)).values())
    with pytest.raises(ValueError, match="Dijkstra"):
        survey["verify"](net, 0, {3: dc[4]}, result["mixed"])


def test_cutoffs_and_unused_distance_reserve(survey):
    net = Network()
    dc = [site(0), site(4)]
    replacements = survey["Inventory"](net, dc, [])
    assert dict(replacements.replacements(dc[0], "j1772", True))["dc"].dm == 200000
    over = survey["Inventory"](net, [site(0), site(4, meters=0.1)], [])
    assert not any(dict(over.replacements(dc[0], "j1772", True)).values())
    d = Driving(Trip(curve="id4", ac_kw=6.6))
    d.range_metric()
    best = survey["Replacement"](site(5, "j1772"), 9000, np.array([4]))
    flat = survey["counts"](net, d, best, True)
    assert flat["normal_10"] == flat["range_10"] == 1
    assert flat["verified"] == flat["ac_2"] == flat["within_2"] == 1
    # The battery holds enough for the short climb alone. Most of the
    # original 10 km allowance must remain after the 0.9 km replacement.
    net.arcs["grade"][4] = 100
    uphill = survey["counts"](net, d, best, False)
    assert uphill["normal_10"] == uphill["range_10"] == 0
    assert uphill["within_10"] == 1 and uphill["verified"] == 0
    missing = survey["counts"](net, d, None, True)
    assert sum(missing.values()) == 2 and missing["origins"] == 1


def test_spherical_filter_crosses_the_antimeridian(survey):
    points = survey["sphere"](np.array([[65, 179.99], [65, -179.99]]) * 1e7)
    assert np.linalg.norm(points[0] - points[1]) == pytest.approx(0.94, abs=0.001)
