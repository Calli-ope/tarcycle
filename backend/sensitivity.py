"""How strong should route preferences be, and which of them matter?

    python -m backend.sensitivity --pairs 100

Routes the evaluation's station pairs (same seed) with our router at several
strengths of the default preferences (`RoutingPreferences.at_strength`), and
with one preference at a time turned off or changed. Routes are scored like in
`evaluate`. Writes `sensitivity.csv`, `sensitivity.md` and the chart
`stress_vs_detour.svg` to data/evaluation/; the chart adds the other engines
from `route_quality.csv` when that file holds the same pairs.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from html import escape
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd

from .app import COVERAGE_DIR
from .evaluate import (
    OUTPUT_FILE,
    Scorer,
    _markdown,
    bootstrap_interval,
    station_pairs,
)
from .gps_layer import load_gps_ways
from .graph import load_graph
from .models import ROUTE_STYLES, RoutingPreferences
from .router import NetworkXRouter


EVALUATION_DIR = OUTPUT_FILE.parent
STRENGTHS = (0.0, 0.25, 0.5, 0.75, 1.0, 1.5)
# One change to the default preferences each.
VARIANTS = {
    "no major-road penalty": {"major_road_factor": 1.0},
    "no cycleway, lane and path bonus": {
        "dedicated_cycleway_factor": 1.0,
        "cycleway_factor": 1.0,
        "path_factor": 1.0,
    },
    "no junction costs": {"signal_delay_s": 0.0, "major_crossing_cost": 0.0, "left_turn_cost": 0.0},
    "no sidewalk penalty": {"sidewalk_factor": 1.0},
    "no speed-limit factors": {"calm_street_factor": 1.0, "fast_road_factor": 1.0},
    "no cobblestone penalty": {"cobblestone_factor": 1.0},
    "no facility-change cost": {"facility_transition_cost": 0.0},
    "no popularity": {"popularity_weight": 0.0},
    "no hills": {"uphill_factor": 0.0},
    "hills x10": {"uphill_factor": 10.0},
}
MEASURES = (
    "detour",
    "share_lts_3plus",
    "share_car_free",
    "share_sidewalk",
    "common_time_min",
    "unsignalled_per_km",
    "signals_per_km",
    "turns_per_km",
    "elevation_gain_m",
)
STYLE_NAMES = {strength: name for name, strength in ROUTE_STYLES.items()}
# Engines drawn beside our router, from route_quality.csv.
OTHER_ENGINES = {
    "valhalla": "Valhalla",
    "brouter_trekking": "BRouter trekking",
    "brouter_low_traffic": "BRouter low-traffic",
}


def strength_name(strength: float) -> str:
    style = STYLE_NAMES.get(strength)
    return f"strength {strength:g}" + (f" ({style})" if style else "")


def configurations(preferences: RoutingPreferences) -> dict[str, RoutingPreferences]:
    configs = {strength_name(s): preferences.at_strength(s) for s in STRENGTHS}
    configs.update({name: replace(preferences, **change) for name, change in VARIANTS.items()})
    return configs


def route_table(
    router: NetworkXRouter, configs: dict[str, RoutingPreferences], pairs: list[tuple]
) -> pd.DataFrame:
    """One row per pair and configuration; detour is against strength 0 (shortest)."""

    scorer = Scorer(router)
    rows = []
    for name, preferences in configs.items():
        engine = router.with_preferences(preferences)
        for index, (origin, destination) in enumerate(pairs):
            try:
                feature = engine.route_geojson(
                    origin.latitude, origin.longitude, destination.latitude, destination.longitude,
                    alternatives=False,
                )["features"][0]
            except nx.NetworkXNoPath:
                continue
            rows.append(
                {
                    "pair": index,
                    "config": name,
                    "elevation_gain_m": feature["properties"]["elevation_gain_m"],
                    **scorer.score(feature["geometry"]["coordinates"]),
                }
            )
    table = pd.DataFrame(rows)
    shortest = table[table["config"] == strength_name(0.0)].set_index("pair")["length_m"]
    table["detour"] = (table["length_m"] / table["pair"].map(shortest)).round(3)
    return table


def summarise(table: pd.DataFrame, reference: str = strength_name(1.0)) -> str:
    means = table.groupby("config", sort=False)[list(MEASURES)].mean()
    shortest, full = means.loc[strength_name(0.0)], means.loc[reference]
    strengths = means.loc[[strength_name(s) for s in STRENGTHS]]
    # How much of the default's stress reduction, and of its detour, each strength gives.
    reduction = shortest["share_lts_3plus"] - full["share_lts_3plus"]
    strengths = strengths[["detour", "share_lts_3plus", "share_car_free", "common_time_min"]].assign(
        **{
            "share of stress reduction": (shortest["share_lts_3plus"] - strengths["share_lts_3plus"])
            / reduction,
            "share of detour": (strengths["detour"] - 1) / (full["detour"] - 1),
        }
    )
    paired = {}
    for column in ("detour", "share_lts_3plus", "elevation_gain_m"):
        pivot = table.pivot(index="pair", columns="config", values=column)
        for config in pivot.columns.drop(reference):
            difference = (pivot[config] - pivot[reference]).dropna().to_numpy()
            low, high = bootstrap_interval(difference)
            paired.setdefault(config, {})[column] = (
                f"{difference.mean():+.3f} [{low:+.3f}, {high:+.3f}]"
            )
    paired = pd.DataFrame(paired).T.reindex([c for c in means.index if c != reference])
    return (
        f"## Strength of the default preferences ({table['pair'].nunique()} pairs)\n\n"
        "Every factor raised to the strength, every additive cost multiplied by it: "
        "0 is the shortest route, 1 the default (quiet).\n\n"
        f"{_markdown(strengths)}\n\n"
        "## One change at a time, all measures (means)\n\n"
        f"{_markdown(means)}\n\n"
        f"## Paired difference from the default, mean [95 % interval]\n\n{_markdown(paired)}\n"
    )


def engine_points(pairs: list[tuple], path: Path = OUTPUT_FILE) -> dict[str, tuple[float, float]]:
    """Other engines' mean detour and stress, if route_quality.csv routed these pairs."""

    if not path.exists():
        return {}
    quality = pd.read_csv(path)
    names = quality.drop_duplicates("pair").set_index("pair")[["origin", "destination"]]
    expected = {index: (a.name, b.name) for index, (a, b) in enumerate(pairs)}
    if {index: tuple(row) for index, row in names.iterrows()} != expected:
        return {}
    valid = quality[quality["valid"].astype(bool)]
    means = valid.groupby("engine")[["detour", "share_lts_3plus"]].mean()
    return {
        label: (float(means.loc[engine, "detour"]), float(means.loc[engine, "share_lts_3plus"]))
        for engine, label in OTHER_ENGINES.items()
        if engine in means.index
    }


def stress_detour_svg(
    curve: list[tuple[str, float, float]], engines: dict[str, tuple[float, float]], pairs: int
) -> str:
    """The chart for the slides: our router's strengths as one line, other engines as dots.

    Points are (label, detour factor, share at stress 3-4). Light theme, static.
    """

    width, height = 900, 540
    left, right, top, bottom = 72, 40, 128, 64
    points = [(x, y) for _, x, y in curve] + list(engines.values())
    x_max = 5 * np.ceil(max(100 * (x - 1) for x, _ in points) * 1.08 / 5)
    y_max = 5 * np.ceil(max(100 * y for _, y in points) * 1.08 / 5)

    def px(detour: float) -> float:
        return left + 100 * (detour - 1) / x_max * (width - left - right)

    def py(share: float) -> float:
        return height - bottom - 100 * share / y_max * (height - top - bottom)

    text, muted, grid, blue, orange = "#191919", "#666666", "#e5e5e5", "#257de0", "#f47230"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Inter, Segoe UI, Helvetica, Arial, sans-serif">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{left}" y="40" font-size="22" font-weight="600" fill="{text}">'
        "Most of the stress reduction costs only a few percent of detour</text>",
        f'<text x="{left}" y="66" font-size="14" fill="{muted}">Means over {pairs} station pairs '
        "1–6 km apart, all scored the same way. Stress: Level of Traffic Stress 3–4.</text>",
    ]
    # Legend, one row above the plot.
    parts += [
        f'<line x1="{left}" y1="96" x2="{left + 24}" y2="96" stroke="{blue}" stroke-width="2"/>',
        f'<circle cx="{left + 12}" cy="96" r="5" fill="{blue}" stroke="#ffffff" stroke-width="2"/>',
        f'<text x="{left + 32}" y="101" font-size="14" fill="{text}">Tarcycle, preferences at strength 0–1.5</text>',
    ]
    if engines:
        parts += [
            f'<circle cx="{left + 330}" cy="96" r="5" fill="{orange}" stroke="#ffffff" stroke-width="2"/>',
            f'<text x="{left + 342}" y="101" font-size="14" fill="{text}">Other routing engines</text>',
        ]
    for tick in np.arange(0, y_max + 0.1, 5):
        y = py(tick / 100)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="{grid}" stroke-width="1"/>')
        parts.append(f'<text x="{left - 10}" y="{y + 4:.1f}" font-size="13" fill="{muted}" text-anchor="end">{tick:.0f} %</text>')
    for tick in np.arange(0, x_max + 0.1, 5):
        x = px(1 + tick / 100)
        parts.append(f'<text x="{x:.1f}" y="{height - bottom + 22}" font-size="13" fill="{muted}" text-anchor="middle">+{tick:.0f} %</text>')
    parts += [
        f'<line x1="{left}" y1="{height - bottom}" x2="{width - right}" y2="{height - bottom}" stroke="#bdbdbd" stroke-width="1"/>',
        f'<text x="{(left + width - right) / 2}" y="{height - 14}" font-size="14" fill="{muted}" text-anchor="middle">'
        "Extra length compared with the shortest route</text>",
        f'<text transform="translate(18 {(top + height - bottom) / 2}) rotate(-90)" font-size="14" fill="{muted}" '
        'text-anchor="middle">Share of route at traffic stress 3–4</text>',
    ]
    line = " ".join(f"{px(x):.1f},{py(y):.1f}" for _, x, y in curve)
    parts.append(f'<polyline points="{line}" fill="none" stroke="{blue}" stroke-width="2" stroke-linejoin="round"/>')
    for label, x, y in curve:
        parts.append(f'<circle cx="{px(x):.1f}" cy="{py(y):.1f}" r="5" fill="{blue}" stroke="#ffffff" stroke-width="2"/>')
        parts.append(f'<text x="{px(x) + 8:.1f}" y="{py(y) - 12:.1f}" font-size="13" fill="{text}">{escape(label)}</text>')
    for label, (x, y) in engines.items():
        parts.append(f'<circle cx="{px(x):.1f}" cy="{py(y):.1f}" r="5" fill="{orange}" stroke="#ffffff" stroke-width="2"/>')
        parts.append(f'<text x="{px(x) + 10:.1f}" y="{py(y) + 4:.1f}" font-size="13" fill="{text}">{escape(label)}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def curve_labels(table: pd.DataFrame) -> list[tuple[str, float, float]]:
    means = table.groupby("config")[["detour", "share_lts_3plus"]].mean()
    labels = []
    for strength in STRENGTHS:
        style = STYLE_NAMES.get(strength)
        label = "shortest" if strength == 0 else f"{strength:g}" + (f" {style.capitalize()}" if style else "")
        row = means.loc[strength_name(strength)]
        labels.append((label, float(row["detour"]), float(row["share_lts_3plus"])))
    return labels


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pairs", type=int, default=100)
    # The evaluation's pairs; seed 1 was used while tuning the router.
    parser.add_argument("--seed", type=int, default=2)
    parser.add_argument("--out", type=Path, default=EVALUATION_DIR / "sensitivity.csv")
    args = parser.parse_args()

    gps_file = COVERAGE_DIR / "gps_ways.geojson"
    router = NetworkXRouter(load_graph(), gps_ways=load_gps_ways(gps_file) if gps_file.exists() else None)
    pairs = station_pairs(args.pairs, args.seed)
    table = route_table(router, configurations(router.preferences), pairs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out, index=False, lineterminator="\n")
    summary = summarise(table)
    args.out.with_name("sensitivity.md").write_text(summary, encoding="utf-8")
    engines = engine_points(pairs)
    chart = args.out.with_name("stress_vs_detour.svg")
    chart.write_text(stress_detour_svg(curve_labels(table), engines, args.pairs), encoding="utf-8")
    print(summary)
    print(f"Written to {args.out}, sensitivity.md and {chart.name}")


if __name__ == "__main__":
    main()
