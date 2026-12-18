from dataclasses import dataclass, replace


# Multiplicative factors (1.0 = a plain road) and additive costs and weights
# (0 = none) of RoutingPreferences; `at_strength` scales both kinds.
FACTORS = (
    "dedicated_cycleway_factor",
    "cycleway_factor",
    "path_factor",
    "sidewalk_factor",
    "cobblestone_factor",
    "major_road_factor",
    "calm_street_factor",
    "fast_road_factor",
)
WEIGHTS = (
    "facility_transition_cost",
    "uphill_factor",
    "signal_delay_s",
    "major_crossing_cost",
    "left_turn_cost",
    "popularity_weight",
)
# Route styles offered in the app, as strengths of the default preferences.
# Measured on 100 station pairs (README, "How strong should preferences be?").
ROUTE_STYLES = {"direct": 0.25, "balanced": 0.5, "quiet": 1.0}
DEFAULT_ROUTE_STYLE = "quiet"


@dataclass(frozen=True)
class RoutingPreferences:
    # Kept within one order of magnitude of a plain road (1.0): much smaller
    # factors make the router zigzag after every short cycleway fragment.
    dedicated_cycleway_factor: float = 0.5
    cycleway_factor: float = 0.7
    path_factor: float = 0.6
    # Footways beside a road without bicycle=yes/designated; use float("inf")
    # to make them unroutable. Other footways count as paths.
    sidewalk_factor: float = 1.5
    cobblestone_factor: float = 2.5
    major_road_factor: float = 3.5
    facility_transition_cost: float = 20.0
    maximum_detour_factor: float = 1.50
    uphill_factor: float = 1.0
    # Roads: 30 km/h or slower (and living streets) are calmer, 60+ km/h or 3+
    # lanes busier. Untagged roads count as the urban 50 km/h.
    calm_street_factor: float = 0.8
    fast_road_factor: float = 1.5
    # Junctions, in metres of riding: traffic lights cost the distance ridden
    # in signal_delay_s (route choice only; travel time always adds the
    # router's SIGNAL_DELAY_S); crossing a major road without lights and
    # turning left at a major junction add a safety penalty.
    signal_delay_s: float = 20.0
    major_crossing_cost: float = 60.0
    left_turn_cost: float = 30.0
    # Travel time. Smart Bikes are mostly e-bikes (assisted up to 25 km/h).
    cycling_speed_kmh: float = 18.0
    # Smart Bike GPS usage (data/gps_coverage/gps_ways.geojson): ways ridden by
    # popularity_saturation_trips or more trips in 2025 cost popularity_weight
    # less, scaled logarithmically down to none at 10 trips. 0 disables it.
    popularity_weight: float = 0.3
    popularity_saturation_trips: float = 5000.0

    def at_strength(self, strength: float) -> "RoutingPreferences":
        """These preferences weakened (below 1) or strengthened (above 1).

        Every factor is raised to `strength` and every additive cost and weight
        multiplied by it: 0 gives the shortest route, 1 these preferences. The
        detour limit, speeds and the popularity scale stay as they are.
        """

        if strength < 0:
            raise ValueError("Strength must not be negative.")
        return replace(
            self,
            **{name: getattr(self, name) ** strength for name in FACTORS},
            **{name: getattr(self, name) * strength for name in WEIGHTS},
        )


@dataclass(frozen=True)
class Station:
    id: int
    name: str
    capacity: int
    longitude: float
    latitude: float

    def as_dict(self) -> dict[str, int | str | float]:
        return {
            "id": self.id,
            "name": self.name,
            "capacity": self.capacity,
            "longitude": self.longitude,
            "latitude": self.latitude,
        }
