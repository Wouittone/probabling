"""Public EV planner argument handling independent of the large map."""

import pytest

from probabling.continent.cli import parser, request


def test_defaults_and_overrides():
    p = parser()
    first = request(p.parse_args([]))
    assert first.battery == 0.8 * 77
    assert first.vot == 0.8
    assert first.max_stops is None
    changed = request(
        p.parse_args(
            [
                "--professional",
                "--soc",
                "0.5",
                "--curve",
                "leaf",
                "--max-stops",
                "0",
                "--deviation-km",
                "5",
                "--deviation-minutes",
                "20",
            ]
        )
    )
    assert changed.vot == 2 and changed.battery == 18 and changed.connector == "chademo"
    assert changed.max_stops == 0 and changed.flexible
    with pytest.raises(SystemExit):
        p.parse_args(["--battery", "1", "--soc", "0.2"])


@pytest.mark.parametrize(
    "opts",
    [
        "--max-stops -1",
        "--deviation-km 2",
        "--deviation-minutes 5",
        "--soc 1.1",
        "--risk deadline",
        "--reach 1",
        "--curve leaf --battery 40",
    ],
)
def test_invalid_requests(opts):
    with pytest.raises(ValueError):
        request(parser().parse_args(opts.split()))
