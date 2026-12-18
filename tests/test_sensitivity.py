import xml.etree.ElementTree as ET

import pandas as pd
import pytest

from backend.models import RoutingPreferences
from backend.sensitivity import (
    STRENGTHS,
    VARIANTS,
    configurations,
    strength_name,
    stress_detour_svg,
    summarise,
)


def test_configurations_cover_every_strength_and_variant():
    configs = configurations(RoutingPreferences())
    assert len(configs) == len(STRENGTHS) + len(VARIANTS)
    assert configs[strength_name(1.0)] == RoutingPreferences()
    assert configs["no hills"].uphill_factor == 0.0
    assert strength_name(0.5) == "strength 0.5 (balanced)"


def test_summary_reports_shares_of_the_default_effect():
    rows = []
    for pair in range(5):
        for strength, detour, stress in ((0.0, 1.0, 0.30), (0.25, 1.02, 0.08), (0.5, 1.05, 0.06),
                                          (0.75, 1.08, 0.055), (1.0, 1.10, 0.05), (1.5, 1.15, 0.05)):
            rows.append({"pair": pair, "config": strength_name(strength), "detour": detour,
                         "share_lts_3plus": stress, **dict.fromkeys(
                             ("share_car_free", "share_sidewalk", "common_time_min", "unsignalled_per_km",
                              "signals_per_km", "turns_per_km", "elevation_gain_m"), 0.0)})
    summary = summarise(pd.DataFrame(rows))
    quarter = next(line for line in summary.splitlines() if line.startswith("| strength 0.25"))
    cells = [cell.strip() for cell in quarter.split("|")[1:-1]]
    # (0.30 - 0.08) / (0.30 - 0.05) of the stress reduction, for 0.02 / 0.10 of the detour.
    assert float(cells[-2]) == pytest.approx(0.88)
    assert float(cells[-1]) == pytest.approx(0.2)


def test_chart_is_valid_svg_with_every_point_labelled():
    curve = [("shortest", 1.0, 0.27), ("0.25 Direct", 1.03, 0.045), ("1 Quiet", 1.17, 0.034)]
    svg = stress_detour_svg(curve, {"Valhalla": (1.10, 0.145)}, 100)
    root = ET.fromstring(svg)
    texts = [element.text for element in root.iter("{http://www.w3.org/2000/svg}text")]
    for label in ("shortest", "0.25 Direct", "1 Quiet", "Valhalla"):
        assert label in texts
    assert len(list(root.iter("{http://www.w3.org/2000/svg}circle"))) == 4 + 2  # points + legend
