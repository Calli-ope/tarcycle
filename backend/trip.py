"""Door-to-door trips by Smart Bike: walk to a station with a bike, ride to a
station with room for it, and walk on to the destination."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .availability import StationStatus, distance_m
from .models import Station
from .router import NetworkXRouter


WALKING_SPEED_KMH = 4.5
# Stations are chosen from straight-line distances times this (streets are
# longer); the legs themselves are routed.
STREET_DETOUR = 1.3
# The nearest stations with a bike (to the start) and with room (to the
# destination) that are compared.
CANDIDATE_STATIONS = 3
MAXIMUM_WALK_M = 1500.0
# Unlocking the bike and returning it.
RENTAL_S = 60.0
# Returning a bike to a station that is nearly empty helps the next rider there:
# such a station is preferred as if it were this much quicker to use.
LOW_STOCK_BIKES = 2
LOW_STOCK_BONUS_S = 120.0

Point = tuple[float, float]
Ride = Callable[[Point, Point], dict[str, Any]]


@dataclass(frozen=True)
class Dock:
    station: Station
    # None when the station has no live status: assumed usable, and shown so.
    status: StationStatus | None

    @property
    def point(self) -> Point:
        return self.station.latitude, self.station.longitude

    def describe(self, renting: bool) -> str:
        if self.status is None:
            return f"{self.station.name} (availability unknown)"
        if renting:
            bikes = self.status.bikes
            return f"{self.station.name} ({bikes} bike{'s' * (bikes != 1)})"
        docks = self.status.free_docks
        if self.low_stock:
            bikes = self.status.bikes
            note = f"{bikes} bike{'s' * (bikes != 1)} left: returning here helps"
        elif docks:
            note = f"{docks} free dock{'s' * (docks != 1)}"
        else:
            note = "no free docks; lock the bike in the station area"
        return f"{self.station.name} ({note})"

    @property
    def low_stock(self) -> bool:
        return self.status is not None and self.status.bikes <= LOW_STOCK_BIKES


def _straight(a: Point, b: Point) -> float:
    return distance_m(a[0], a[1], b[0], b[1])


def _walk_seconds(metres: float) -> float:
    return metres / (WALKING_SPEED_KMH / 3.6)


def choose_docks(
    origin: Point, destination: Point, docks: list[Dock], cycling_speed_kmh: float
) -> tuple[Dock, Dock] | None:
    """The stations giving the quickest estimated trip, or None if walking the
    whole way is quicker or no station is in reach."""

    def nearest(point: Point, usable: Callable[[StationStatus], bool]) -> list[Dock]:
        reachable = [
            dock
            for dock in docks
            if (dock.status is None or usable(dock.status))
            and _straight(point, dock.point) <= MAXIMUM_WALK_M
        ]
        return sorted(reachable, key=lambda dock: _straight(point, dock.point))[
            :CANDIDATE_STATIONS
        ]

    walking = _walk_seconds(STREET_DETOUR * _straight(origin, destination))
    best, best_score = None, float("inf")
    for pickup in nearest(origin, lambda status: status.can_rent):
        for drop_off in nearest(destination, lambda status: status.can_return):
            if pickup.station.id == drop_off.station.id:
                continue
            seconds = (
                _walk_seconds(STREET_DETOUR * _straight(origin, pickup.point))
                + STREET_DETOUR * _straight(pickup.point, drop_off.point) / (cycling_speed_kmh / 3.6)
                + RENTAL_S
                + _walk_seconds(STREET_DETOUR * _straight(drop_off.point, destination))
            )
            # The low-stock bonus picks among stations; it never beats walking.
            score = seconds - LOW_STOCK_BONUS_S * drop_off.low_stock
            if seconds < walking and score < best_score:
                best, best_score = (pickup, drop_off), score
    return best


def _walk(walker: NetworkXRouter, start: Point, end: Point, leg: str, arrival: str) -> dict:
    feature = walker.route_geojson(*start, *end, alternatives=False)["features"][0]
    properties = feature["properties"]
    properties["leg"] = leg
    properties["time_minutes"] = round(
        _walk_seconds(properties["route_length_m"]) / 60, 1
    )
    properties["directions"] = [*properties.get("directions", [])[:-1], _step(arrival)]
    return feature


def _step(instruction: str) -> dict[str, Any]:
    return {"instruction": instruction, "length_m": 0.0}


def plan_trip(
    origin: Point,
    destination: Point,
    docks: list[Dock],
    walker: NetworkXRouter,
    ride: Ride,
    cycling_speed_kmh: float,
    live: bool,
) -> dict[str, Any]:
    """Walking legs and the ride (with its alternative, if any) as one
    FeatureCollection; each feature's `leg` is walk_to, ride, walk_from or walk."""

    chosen = choose_docks(origin, destination, docks, cycling_speed_kmh)
    if chosen is None:
        return {
            "type": "FeatureCollection",
            "trip": {
                "walk_only": True,
                "live_availability": live,
                "reason": "Walking is quicker than fetching and returning a bike here.",
            },
            "features": [_walk(walker, origin, destination, "walk", "You have arrived.")],
        }
    pickup, drop_off = chosen
    take = pickup.describe(renting=True)
    leave = drop_off.describe(renting=False)
    rides = ride(pickup.point, drop_off.point)["features"]
    for feature in rides:
        properties = feature["properties"]
        properties["leg"] = "ride"
        steps = properties.get("directions") or []
        properties["directions"] = [
            *steps[:-1], _step(f"Return the bike at {drop_off.station.name}.")
        ] if steps else []
    return {
        "type": "FeatureCollection",
        "trip": {
            "walk_only": False,
            "live_availability": live,
            "pickup": take,
            "drop_off": leave,
            "rental_minutes": round(RENTAL_S / 60, 1),
        },
        "features": [
            _walk(walker, origin, pickup.point, "walk_to", f"Take a bike at {take}."),
            *rides,
            _walk(walker, drop_off.point, destination, "walk_from", "You have arrived."),
        ],
    }
