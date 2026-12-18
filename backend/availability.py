"""Live bikes and free spaces per Smart Bike station.

From the official public station API (also read by the poller on branch
`poller`). Field meanings: "RR2021 Tartu - Bike share public API explanation".
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.request import Request, urlopen

from .models import Station


API_URL = os.getenv(
    "TARCYCLE_STATION_API_URL", "https://api.ratas.tartu.ee/cxf/am/station/map/search"
)
# POST-only; the body pages through stations (110 in 2026).
REQUEST_BODY = {"start": 0, "limit": 500}
USER_AGENT = "Tarcycle/0.1 (cycling research prototype)"
TIMEOUT_S = 10
# Station status changes with every rental; a minute old is recent enough.
MAXIMUM_AGE_S = 60.0
# A station in our list without a same-named API station takes the nearest one
# within this distance (the two lists place stations up to ~30 m apart).
MATCH_M = 100.0


class AvailabilityUnavailable(RuntimeError):
    """The station API did not answer usefully."""


@dataclass(frozen=True)
class StationStatus:
    name: str
    latitude: float
    longitude: float
    is_open: bool
    # All bikes locked at the station, in docks or in its area.
    bikes: int
    free_docks: int
    # Virtual stations, and the area around physical ones, take bikes beyond
    # the docks (locked with the bike's own lock).
    free_spaces: int

    @property
    def can_rent(self) -> bool:
        return self.is_open and self.bikes > 0

    @property
    def can_return(self) -> bool:
        return self.is_open and (self.free_docks > 0 or self.free_spaces > 0)


def parse_statuses(payload: dict[str, Any]) -> list[StationStatus]:
    statuses = []
    for station in payload["results"]:
        centre = station.get("areaCentroid") or {}
        if "latitude" not in centre or "longitude" not in centre:
            continue
        statuses.append(
            StationStatus(
                name=str(station.get("name", "")).strip(),
                latitude=float(centre["latitude"]),
                longitude=float(centre["longitude"]),
                is_open=station.get("stationStatus") == "OPEN",
                bikes=int(station.get("totalLockedCycleCount") or 0),
                free_docks=int(station.get("freeDocksCount") or 0),
                free_spaces=int(station.get("freeSpacesCount") or 0),
            )
        )
    return statuses


def fetch_statuses(url: str = API_URL) -> list[StationStatus]:
    request = Request(
        url,
        data=json.dumps(REQUEST_BODY).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urlopen(request, timeout=TIMEOUT_S) as response:
            return parse_statuses(json.load(response))
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise AvailabilityUnavailable(f"Station status unavailable: {error}") from error


def distance_m(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> float:
    """Straight-line metres; flat-earth, fine within a city."""

    x = (lon_b - lon_a) * 111_320 * math.cos(math.radians((lat_a + lat_b) / 2))
    return math.hypot(x, (lat_b - lat_a) * 111_320)


def match_statuses(
    stations: list[Station], statuses: list[StationStatus]
) -> dict[int, StationStatus]:
    """Each station's live status, by name, else the nearest within MATCH_M."""

    by_name = {status.name.lower(): status for status in statuses}
    matched = {}
    for station in stations:
        status = by_name.get(station.name.strip().lower())
        if status is None and statuses:
            nearest = min(
                statuses,
                key=lambda s: distance_m(station.latitude, station.longitude, s.latitude, s.longitude),
            )
            if (
                distance_m(station.latitude, station.longitude, nearest.latitude, nearest.longitude)
                <= MATCH_M
            ):
                status = nearest
        if status is not None:
            matched[station.id] = status
    return matched


class LiveAvailability:
    """Station status, fetched at most once a minute; None while the API is down."""

    def __init__(
        self,
        fetch: Callable[[], list[StationStatus]] = fetch_statuses,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.Lock()
        self._statuses: list[StationStatus] | None = None
        self._fetched_at = -math.inf

    def statuses(self) -> list[StationStatus] | None:
        with self._lock:
            if self._clock() - self._fetched_at >= MAXIMUM_AGE_S:
                try:
                    self._statuses = self._fetch()
                except AvailabilityUnavailable:
                    self._statuses = None
                # Also after a failure, so a dead API is not asked on every request.
                self._fetched_at = self._clock()
            return self._statuses
