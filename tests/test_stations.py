"""Public charging overlays stay distinct and never infer AC from a DC plug."""

import json
from types import SimpleNamespace

import pytest

from probabling.continent.stations import afdc_sites, load, prepare


def unit(level, **ports):
    return {
        "charging_level": level,
        "connectors": {
            name: {"port_count": count, "power_kw": power}
            for name, (count, power) in ports.items()
        },
    }


def snapshot(path):
    site = {
        "access_code": "public",
        "status_code": "E",
        "id": 123,
        "latitude": 36,
        "longitude": -115,
        "country": "US",
        "ev_charging_units": [
            unit("dc_fast", TESLA=(4, 250), J1772COMBO=(2, 150), CHADEMO=(1, None)),
            unit("1", J1772=(1, 1.4)),
            unit("2", TESLA=(2, 11), J1772=(1, 6.6), J1772COMBO=(1, 10)),
            unit("2", J1772=(2, 7.2)),
            unit("2", J1772=(0, 10), TESLA=(1, 120)),
        ],
    }
    rows = [
        site,
        dict(site, id=124, restricted_access=True),
        dict(site, id=125, access_code="private"),
        dict(site, id=126, status_code="T"),
        dict(site, id=127, ev_charging_units=[unit("2", J1772=(2, None))]),
        dict(site, id=128, ev_charging_units=[unit("2", J1772=(1, 1.4))]),
    ]
    path.write_text(json.dumps({"fuel_stations": rows, "total_results": len(rows)}))


def test_separate_overlays_for_dual_mode_sites(tmp_path):
    source = tmp_path / "afdc-l2.json"
    snapshot(source)
    (tmp_path / "afdc.json").write_bytes(source.read_bytes())
    (tmp_path / "osm_stations.csv").touch()
    network = SimpleNamespace(directory=tmp_path, snap=lambda point, radius: (1, 20.5))
    with pytest.raises(FileNotFoundError, match="--level2"):
        load(tmp_path, level2=True)
    dc, _ = prepare(network, tmp_path)
    ac, n = prepare(network, tmp_path, level2=True)
    assert n == 0
    assert {s.name for s in dc + ac} == {"afdc-123"}
    assert {s.plug: s.kw for s in ac} == {"j1772": 7.2, "nacs-ac": 11}
    assert {s.plug: s.kw for s in dc} == {"ccs": 150, "nacs": 250, "chademo": 50}
    assert not any(s.estimated for s in ac)
    assert load(tmp_path) == dc
    assert load(tmp_path, level2=True) == ac


def test_reject_incomplete_download(tmp_path):
    path = tmp_path / "stations.json"
    path.write_text('{"total_results":3,"fuel_stations":[]}')
    with pytest.raises(ValueError, match="Incomplete AFDC"):
        list(afdc_sites(path))


def test_ac_and_dc_duplicates_cannot_bypass_an_outage():
    from dataclasses import replace

    from probabling.continent.stations import Station, compatible

    dc = Station("fast", 4, 50, 20, 45, -72, "ccs", "", "US")
    ac = replace(dc, name="local", plug="j1772", kw=6, meters=5)
    sites = [ac, dc]
    assert compatible(sites, "ccs", (), ac_plug="j1772") == {4: dc}
    assert compatible(sites, "ccs", (), ac_plug="j1772", shortest_access=True) == {
        4: ac
    }
    assert not compatible(sites, "ccs", ("fast",), ac_plug="j1772")
