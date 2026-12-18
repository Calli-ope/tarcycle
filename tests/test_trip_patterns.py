import pandas as pd
import pytest

from backend.trip_patterns import clean, concentration, hills, local_start, net_flow


def test_export_times_are_utc_plus_two_all_year():
    times = local_start(pd.Series(["2025-01-15", "2025-07-15"]), pd.Series(["08:00:00+00", "08:00:00"]))
    # Winter clock is UTC+2, summer UTC+3.
    assert list(times.dt.hour) == [8, 9]


def trips(rows):
    return pd.DataFrame(rows, columns=["UnlockedAt", "UnlockedAtTime", "StartStationName",
                                       "EndStationName", "Length", "DurationMinutes", "CycleType"])


def test_clean_drops_workshop_aborted_and_overlong_rentals():
    raw = trips([
        ["2025-05-05", "08:00:00", "A", "B", 2.0, 10.0, "Pedelec"],
        ["2025-05-05", "08:00:00", "A", "Töökoda", 2.0, 10.0, "Pedelec"],
        ["2025-05-05", "08:00:00", "A", "B", 0.0, 10.0, "Pedelec"],
        ["2025-05-05", "08:00:00", "A", "B", 2.0, 1.0, "Pedelec"],
        ["2025-05-05", "08:00:00", "A", "B", 2.0, 400.0, "Pedelec"],
    ])
    kept = clean(raw)
    assert len(kept) == 1
    assert kept["speed_kmh"].iloc[0] == pytest.approx(12.0)


def test_hills_and_net_flow():
    kept = clean(trips([
        ["2025-05-05", "06:30:00", "Low", "High", 2.0, 10.0, "Bike"],
        ["2025-05-05", "06:30:00", "High", "Low", 2.0, 10.0, "Bike"],
        ["2025-05-05", "06:30:00", "High", "Low", 2.0, 5.0, "Bike"],
    ]))
    table = hills(kept, {"low": 30.0, "high": 60.0})
    assert table.loc["Bike", "share uphill"] == pytest.approx(1 / 3, abs=0.001)
    # Started 06:30 export time = 07:30 local (summer), a Monday: morning window.
    flow = net_flow(kept, (7, 8))
    assert flow["Low"] == 1.0 and flow["High"] == -1.0


def test_concentration_takes_the_busiest_ways_first():
    ways = pd.DataFrame({"trips": [1000, 10, 10], "km": [1.0, 5.0, 5.0]})
    # 1000 of 1100 trip-km on the first kilometre.
    assert concentration(ways, (0.5,)) == {0.5: 1.0}
