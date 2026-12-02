import math

import pytest

from backend.availability import (
    AvailabilityUnavailable,
    LiveAvailability,
    StationStatus,
    match_statuses,
    parse_statuses,
)
from backend.models import FACTORS, WEIGHTS, RoutingPreferences, Station
from backend.router import NetworkXRouter
from backend.trip import Dock, choose_docks, plan_trip
from tests.test_router import END, LAT, LON, START, road_graph


A = (LAT, LON)
B = (LAT + 0.009, LON)


def test_strength_zero_is_neutral_and_one_is_unchanged():
    preferences = RoutingPreferences()
    neutral = preferences.at_strength(0.0)
    assert all(getattr(neutral, name) == 1.0 for name in FACTORS)
    assert all(getattr(neutral, name) == 0.0 for name in WEIGHTS)
    assert neutral.maximum_detour_factor == preferences.maximum_detour_factor
    assert preferences.at_strength(1.0) == preferences
    assert preferences.at_strength(0.5).major_road_factor == pytest.approx(math.sqrt(3.5))
    with pytest.raises(ValueError):
        preferences.at_strength(-1.0)


def test_router_with_other_preferences_leaves_the_original_alone():
    router = NetworkXRouter(road_graph())
    shortest = router.with_preferences(router.preferences.at_strength(0.0))

    def length(engine):
        return engine.route_geojson(*START, *END)["features"][0]["properties"]["route_length_m"]

    # Quiet takes the plain road (1300 m); neutral costs the direct major road (1000 m).
    assert length(router) == pytest.approx(length(shortest) + 300, abs=2)
    assert shortest.graph is router.graph
    assert router.preferences == RoutingPreferences()


def test_a_weaker_style_prices_traffic_lights_lower_but_waits_as_long():
    graph = road_graph()
    graph.nodes["plain"]["highway"] = "traffic_signals"
    router = NetworkXRouter(graph)
    direct = router.with_preferences(router.preferences.at_strength(0.25))
    through = (("a", "plain", 0), ("plain", "b", 0))
    assert router._junction(*through) == pytest.approx((100.0, 20.0))
    assert direct._junction(*through) == pytest.approx((25.0, 20.0))


def test_no_alternative_when_not_asked_for():
    router = NetworkXRouter(road_graph())
    assert len(router.route_geojson(*START, *END, alternatives=False)["features"]) == 1


def payload(*stations):
    return {
        "total": len(stations),
        "results": [
            {
                "name": name,
                "stationStatus": "OPEN",
                "totalLockedCycleCount": bikes,
                "freeDocksCount": docks,
                "freeSpacesCount": 0,
                "areaCentroid": {"latitude": lat, "longitude": lon},
            }
            for name, lat, lon, bikes, docks in stations
        ],
    }


def test_statuses_match_by_name_else_by_distance():
    statuses = parse_statuses(
        payload(("Raekoja", *A, 3, 0), ("Elsewhere", B[0] + 0.0003, B[1], 0, 5))
    )
    stations = [
        Station(1, "raekoja ", 10, LON, LAT),
        Station(2, "Renamed", 10, B[1], B[0]),
        Station(3, "Far away", 10, LON + 0.05, LAT),
    ]
    matched = match_statuses(stations, statuses)
    assert matched[1].bikes == 3 and matched[1].can_rent and not matched[1].can_return
    assert matched[2].free_docks == 5 and matched[2].can_return
    assert 3 not in matched


def test_live_availability_is_cached_and_survives_a_dead_api():
    calls = []
    now = [0.0]

    def fetch():
        calls.append(now[0])
        if len(calls) > 1:
            raise AvailabilityUnavailable("down")
        return []

    live = LiveAvailability(fetch, clock=lambda: now[0])
    assert live.statuses() == [] and live.statuses() == []
    assert len(calls) == 1
    now[0] = 61.0
    assert live.statuses() is None
    assert live.statuses() is None
    assert len(calls) == 2


def status(bikes, docks):
    return StationStatus("", 0.0, 0.0, True, bikes, docks, 0)


def test_docks_skip_stations_without_bikes_or_room():
    empty = Dock(Station(1, "Empty", 10, LON, LAT), status(0, 5))
    near = Dock(Station(2, "Near start", 10, LON, LAT + 0.0005), status(4, 0))
    full = Dock(Station(3, "Full", 10, B[1], B[0]), status(2, 0))
    near_end = Dock(Station(4, "Near end", 10, B[1], B[0] + 0.0005), status(0, 3))
    pickup, drop_off = choose_docks(START, END, [empty, near, full, near_end], 18.0)
    assert (pickup.station.name, drop_off.station.name) == ("Near start", "Near end")


def test_walking_wins_over_a_bike_for_a_short_trip():
    # 330 m to walk, or 300 m sideways to a station at each end.
    docks = [
        Dock(Station(1, "One", 10, LON + 0.005, LAT), None),
        Dock(Station(2, "Two", 10, LON + 0.005, LAT + 0.003), None),
    ]
    assert choose_docks(A, (LAT + 0.003, LON), docks, 18.0) is None
    # Stations at the doors: riding is quicker even for this short trip.
    at_doors = [
        Dock(Station(1, "One", 10, LON, LAT), None),
        Dock(Station(2, "Two", 10, LON, LAT + 0.003), None),
    ]
    assert choose_docks(A, (LAT + 0.003, LON), at_doors, 18.0) is not None


def test_trip_walks_rides_and_walks_on():
    router = NetworkXRouter(road_graph())
    walker = router.with_preferences(router.preferences.at_strength(0.0))
    docks = [
        Dock(Station(1, "South", 10, LON, LAT), status(5, 0)),
        Dock(Station(2, "North", 10, B[1], B[0]), status(4, 2)),
    ]
    trip = plan_trip(
        START, END, docks, walker, lambda s, e: router.route_geojson(*s, *e), 18.0, True
    )
    legs = [feature["properties"]["leg"] for feature in trip["features"]]
    assert legs[0] == "walk_to" and legs[-1] == "walk_from" and "ride" in legs
    assert trip["trip"]["pickup"] == "South (5 bikes)"
    assert trip["trip"]["drop_off"] == "North (2 free docks)"
    walk_to = trip["features"][0]["properties"]
    assert walk_to["directions"][-1]["instruction"] == "Take a bike at South (5 bikes)."
    assert walk_to["time_minutes"] == pytest.approx(walk_to["route_length_m"] / 75, abs=0.1)
    ride = trip["features"][1]["properties"]
    assert ride["directions"][-1]["instruction"] == "Return the bike at North."


def test_a_nearly_empty_station_is_preferred_for_the_return():
    start = Dock(Station(1, "Start", 10, LON, LAT), status(5, 5))
    # At the destination, but full of bikes; 70 m further (about 1.5 minutes
    # more walking and riding), two bikes left.
    nearest = Dock(Station(2, "Nearest", 10, B[1], B[0]), status(8, 5))
    low = Dock(Station(3, "Low", 10, B[1], B[0] + 0.00063), status(2, 5))
    assert choose_docks(A, B, [start, nearest, low], 18.0)[1].station.name == "Low"
    assert low.describe(renting=False) == "Low (2 bikes left: returning here helps)"
    # Not when it is much further away (1 km).
    far = Dock(Station(3, "Far", 10, B[1], B[0] + 0.009), status(2, 5))
    assert choose_docks(A, B, [start, nearest, far], 18.0)[1].station.name == "Nearest"
