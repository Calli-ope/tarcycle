"""How Smart Bike riders use the system: seasons, hours, e-bikes on hills,
the daily flow of bikes between stations, and how concentrated riding is.

    python -m backend.trip_patterns

Reads the private 2025 trip export (`routes_2025.csv` under data/raw/) and the
committed GPS-usage layer; writes only aggregates to
data/evaluation/trip_patterns.md. Personal columns are never read.

Cleaning follows the prediction branch (`prediction/trips.py`): the export's
times are UTC+2 all year, a "+00" suffix carries no information; trips at the
workshop or an undetermined station are faulty bikes; under 2 minutes or zero
length is an aborted rental. Rentals over 5 hours are left out here too.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
import shapely
from pyproj import Transformer
from shapely.geometry import shape

from .app import COVERAGE_DIR, STATIONS_FILE
from .evaluate import OUTPUT_FILE, _markdown
from .graph import ROOT_DIR, TERRAIN_DIR
from .stations import load_stations


COLUMNS = [
    "UnlockedAt",
    "UnlockedAtTime",
    "StartStationName",
    "EndStationName",
    "Length",
    "DurationMinutes",
    "CycleType",
]
EXPORT_UTC_OFFSET = pd.Timedelta(hours=2)
LOCAL_TZ = "Europe/Tallinn"
NOT_STATIONS = ("töökoda", "undetermined", "määramata")
MINIMUM_MINUTES = 2.0
MAXIMUM_MINUTES = 300.0
# Plausible door-to-door speeds; outside them the bike was parked or the record is wrong.
SPEED_KMH = (3.0, 35.0)
# A trip counts as uphill or downhill when its stations' heights differ by more than this.
HILL_M = 15.0
MORNING, AFTERNOON = (7, 8), (16, 17)
REPORT_FILE = OUTPUT_FILE.with_name("trip_patterns.md")


def local_start(date: pd.Series, time: pd.Series) -> pd.Series:
    naive = pd.to_datetime(date + " " + time.str.slice(0, 8), format="%Y-%m-%d %H:%M:%S", errors="coerce")
    return (naive - EXPORT_UTC_OFFSET).dt.tz_localize("UTC").dt.tz_convert(LOCAL_TZ)


def clean(trips: pd.DataFrame) -> pd.DataFrame:
    names = trips["StartStationName"].str.lower() + " " + trips["EndStationName"].str.lower()
    start = local_start(trips["UnlockedAt"], trips["UnlockedAtTime"])
    kept = trips.assign(start=start)[
        ~names.str.contains("|".join(NOT_STATIONS))
        & (trips["Length"] > 0)
        & trips["DurationMinutes"].between(MINIMUM_MINUTES, MAXIMUM_MINUTES)
        & start.notna()
    ].copy()
    kept["speed_kmh"] = kept["Length"] / (kept["DurationMinutes"] / 60)
    return kept


def station_heights(path: Path = STATIONS_FILE, terrain: Path = TERRAIN_DIR) -> dict[str, float]:
    """Ground height at each station (lower-case name) inside the terrain tiles."""

    to_grid = Transformer.from_crs("EPSG:4326", "EPSG:3301", always_xy=True)
    tiles = [rasterio.open(file) for file in sorted(terrain.glob("*_dtm_5m.tif"))]
    heights = {}
    for station in load_stations(path):
        x, y = to_grid.transform(station.longitude, station.latitude)
        for tile in tiles:
            box = tile.bounds
            if box.left <= x < box.right and box.bottom <= y < box.top:
                value = float(next(tile.sample([(x, y)]))[0])
                if tile.nodata is None or not np.isclose(value, tile.nodata):
                    heights[station.name.strip().lower()] = value
                break
    for tile in tiles:
        tile.close()
    return heights


def hills(trips: pd.DataFrame, heights: dict[str, float]) -> pd.DataFrame:
    """Per bike type: share of climbing trips among those between stations
    more than HILL_M apart in height, and median speed up and down."""

    rise = trips["EndStationName"].str.strip().str.lower().map(heights) - trips[
        "StartStationName"
    ].str.strip().str.lower().map(heights)
    steep = trips.assign(uphill=rise > 0)[rise.abs() > HILL_M]
    groups = steep.groupby("CycleType")
    return pd.DataFrame(
        {
            "trips": groups.size().map("{:,}".format),
            "share uphill": groups["uphill"].mean().round(3),
            "km/h uphill": steep[steep["uphill"]].groupby("CycleType")["speed_kmh"].median().round(1),
            "km/h downhill": steep[~steep["uphill"]].groupby("CycleType")["speed_kmh"].median().round(1),
        }
    )


def net_flow(trips: pd.DataFrame, hours: tuple[int, ...]) -> pd.Series:
    """Bikes gained (returns - rentals) per station and working day in these
    starting hours."""

    weekdays = trips[trips["start"].dt.dayofweek < 5]
    days = weekdays["start"].dt.date.nunique()
    window = weekdays[weekdays["start"].dt.hour.isin(hours)]
    gained = window["EndStationName"].value_counts().sub(
        window["StartStationName"].value_counts(), fill_value=0
    )
    return gained / days


def concentration(ways: pd.DataFrame, shares=(0.5, 0.8)) -> dict[float, float]:
    """Kilometres of the busiest ridden ways that carry each share of trip-kilometres.

    `ways` has `trips` and `km` per way."""

    ordered = ways.sort_values("trips", ascending=False)
    trip_km = (ordered["trips"] * ordered["km"]).cumsum()
    trip_km /= trip_km.iloc[-1]
    km = ordered["km"].cumsum().to_numpy()
    return {share: float(km[np.searchsorted(trip_km.to_numpy(), share)]) for share in shares}


def gps_ways(path: Path) -> pd.DataFrame:
    """Ridden ways from the GPS-usage layer, with their ridden length in km."""

    features = json.loads(path.read_text(encoding="utf-8"))["features"]
    latitude = 58.38
    scale = [np.cos(np.radians(latitude)) * 111.32, 111.32]
    return pd.DataFrame(
        [
            {
                "trips": feature["properties"]["trips"],
                "edge_class": feature["properties"]["edge_class"],
                "km": shapely.transform(shape(feature["geometry"]), lambda xy: xy * scale).length,
            }
            for feature in features
        ]
    )


def report(trips: pd.DataFrame, heights: dict[str, float], ways: pd.DataFrame | None) -> str:
    start = trips["start"]
    weekday = start.dt.dayofweek < 5
    per_day = {
        label: round(len(part) / part["start"].dt.date.nunique())
        for label, part in (("working day", trips[weekday]), ("weekend day", trips[~weekday]))
    }
    hours = pd.DataFrame(
        {
            label: (part["start"].dt.hour.value_counts(normalize=True).sort_index() * 100).round(1)
            for label, part in (("working days, %", trips[weekday]), ("weekends, %", trips[~weekday]))
        }
    ).fillna(0)
    months = start.dt.month.value_counts().sort_index().rename("trips").to_frame()
    moving = trips[trips["StartStationName"] != trips["EndStationName"]]
    moving = moving[moving["speed_kmh"].between(*SPEED_KMH)]
    bikes = moving.groupby("CycleType").agg(
        trips=("speed_kmh", "size"),
        median_km=("Length", "median"),
        median_minutes=("DurationMinutes", "median"),
        median_kmh=("speed_kmh", "median"),
    ).round(2)
    bikes["trips"] = bikes["trips"].map("{:,}".format)
    morning, afternoon = net_flow(moving, MORNING), net_flow(moving, AFTERNOON)
    flows = pd.DataFrame({"07-09 h": morning, "16-18 h": afternoon}).fillna(0).round(1)
    busiest = flows.loc[flows["07-09 h"].abs().sort_values(ascending=False).index[:10]]
    text = [
        f"## Trips ({len(trips):,} after cleaning)\n",
        f"Per {', per '.join(f'{k}: {v:,}' for k, v in per_day.items())}. "
        f"{(trips['StartStationName'] == trips['EndStationName']).mean():.1%} end where they started.\n",
        f"### Per month (local time; July and August have export outages)\n\n{_markdown(months.T)}\n",
        f"### Starts per hour\n\n{_markdown(hours.T)}\n",
        f"### Bike types (trips between two stations at {SPEED_KMH[0]:g}-{SPEED_KMH[1]:g} km/h)\n\n"
        f"{_markdown(bikes)}\n",
        f"### Hills: trips between stations more than {HILL_M:g} m apart in height\n\n"
        f"{_markdown(hills(moving, heights))}\n\n"
        f"Station heights from the 5 m terrain model ({len(heights)} stations inside its tiles). "
        "Trips go both ways equally often only if riders do not avoid climbing.\n",
        "### Bikes gained per station and working day (returns minus rentals, by start time)\n\n"
        f"Correlation of morning and afternoon flows across stations: "
        f"{morning.corr(afternoon.reindex(morning.index).fillna(0)):.2f}. "
        f"The ten stations with the largest morning flows:\n\n{_markdown(busiest)}\n",
    ]
    if ways is not None:
        km = concentration(ways)
        total = ways["km"].sum()
        trip_km = ways["trips"] * ways["km"]
        by_class = pd.DataFrame(
            {
                "share of length": ways.groupby("edge_class")["km"].sum() / total,
                "share of trip-km": trip_km.groupby(ways["edge_class"]).sum() / trip_km.sum(),
            }
        ).round(3)
        text.append(
            "### Where riding concentrates (GPS layer, ways ridden by at least 10 trips)\n\n"
            f"{total:,.0f} km of ridden ways. The busiest {km[0.5]:.0f} km ({km[0.5] / total:.0%}) "
            f"carry half of the trip-kilometres, the busiest {km[0.8]:.0f} km "
            f"({km[0.8] / total:.0%}) 80 %. Trip-km = a way's median trips x its ridden length; "
            "ways are classed by the nearest OSM way, unlike the cell-based shares in "
            f"summary.json.\n\n{_markdown(by_class)}\n"
        )
    return "\n".join(text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--routes", type=Path, default=None, help="routes_2025.csv (default: under data/raw)")
    parser.add_argument("--out", type=Path, default=REPORT_FILE)
    args = parser.parse_args()
    routes = args.routes or next((ROOT_DIR / "data" / "raw").rglob("routes_2025.csv"), None)
    if routes is None:
        raise FileNotFoundError("routes_2025.csv not found under data/raw; pass --routes")
    trips = clean(pd.read_csv(routes, usecols=COLUMNS))
    ways_file = COVERAGE_DIR / "gps_ways.geojson"
    summary = report(trips, station_heights(), gps_ways(ways_file) if ways_file.exists() else None)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(summary, encoding="utf-8")
    print(summary)
    print(f"Written to {args.out}")


if __name__ == "__main__":
    main()
