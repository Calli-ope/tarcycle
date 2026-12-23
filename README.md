# Tarcycle

Bicycle-routing prototype for Tartu. It routes between bike-rack stations
(`Rattaparklad.csv`), addresses, map clicks or typed coordinates
(`58.38, 26.72`) with its own OSMnx/NetworkX cost model, or with local Valhalla
or BRouter servers for comparison, and lists turn-by-turn directions. Between
addresses it plans a Smart Bike trip by default: walk to a station that has a
bike now, ride, and walk on from a station with room (see "Smart Bike trips").
The route style (Direct, Balanced, Quiet) sets how strongly our cost model
avoids traffic. Frontend: MapLibre GL JS; markers can be dragged to re-plan.
Addresses are looked up with Nominatim (cached) and autocompleted with Photon.

## Run

```powershell
python -m pip install -r requirements.txt
python -m backend.graph                      # build the graph once (~1 min, Overpass with mirror fallback)
python -m uvicorn backend.app:app --reload   # API and frontend at http://127.0.0.1:8000
```

Without the build step, the app builds the graph in the background. When
`OSM_MODEL` in `backend/graph.py` changes, the app keeps using the old cache so
a busy Overpass server never blocks routing; run `python -m backend.graph` to
update it. Tests: `python -m pytest`.

## Valhalla and BRouter (optional)

```powershell
New-Item -ItemType Directory -Force brouter-data/segments4
Invoke-WebRequest https://brouter.de/brouter/segments4/E25_N55.rd5 -OutFile brouter-data/segments4/E25_N55.rd5
docker compose up -d
```

Pick the engine under "Router" in the page. The app expects Valhalla at
`http://127.0.0.1:8002` and BRouter at `http://127.0.0.1:17777`
(`TARCYCLE_VALHALLA_URL`, `TARCYCLE_BROUTER_URL`). If an engine is not
reachable, NetworkX routes instead and the status line says so. Valhalla's
directions are its own, and BRouter's profile returns none here.

- **Valhalla** builds tiles from the Estonia extract into `valhalla-data/` on
  first start. Costing: `BICYCLE_COSTING` in `backend/valhalla.py`;
  `use_hills` only works after building with `build_elevation: "True"` in
  `docker-compose.yml`. Alternatives come from `alternates`.
- **BRouter** uses the `trekking` profile (`TARCYCLE_BROUTER_PROFILE` for
  another, e.g. `fastbike-verylowtraffic`). Alternatives come from
  `alternativeidx=1`. No release image reads segment format v11 yet, so the
  nightly image is pinned by digest; when updating it, download a fresh
  segment file too.

## NetworkX routing model

**Graph** (`cache/tartu_bike.graphml`): OSMnx's bike network plus every
footway without `bicycle=no`, over Tartu and the convex hull of all stations plus
1.5 km, as some stations are in villages outside the city. One-way ways open to
bikes both ways (`oneway:bicycle=no`, `bicycle:backward=yes`, contraflow
`cycleway*`) get a reverse edge, which OSMnx would not add. Uphill grades are
sampled along each edge from `data/*_dtm_5m.tif` (four tiles, central Tartu).

**Edge cost** = length × factors from `RoutingPreferences` in
`backend/models.py`:

| Factor | Applies to | Value |
|---|---|---|
| Dedicated cycleway | `highway=cycleway`, or path/footway with `bicycle=designated` | 0.5 |
| Path | path, track, pedestrian, footways away from roads (parks, riverside) | 0.6 |
| Lane or track | `cycleway*` lane/track/shared on a road; cycleways beside a major road | 0.7 |
| Sidewalk | footway beside a road without `bicycle=yes/designated` (`float("inf")` forbids) | 1.5 |
| Calm / fast road | roads only: `maxspeed` ≤ 30 or living street / ≥ 60 or 3+ lanes; untagged = 50 km/h | 0.8 / 1.5 |
| Cobblestones | `surface=cobblestone/sett` | 2.5 |
| Major road | primary, secondary, tertiary, trunk | 3.5 |
| Uphill | average uphill grade g | 1 + g |
| Popularity | Smart Bike trips on the way, see below | 1 − 0.3·p |

"Beside" means within 25 m at a quarter, half and three quarters of the way's
length (e.g. the tracks along Turu and Narva mnt).

**Junctions** are priced in metres when passing into the next edge: traffic
lights (`highway=traffic_signals`, `crossing=traffic_signals` or
`crossing:signals=yes`) cost the distance ridden in 20 s, an unsignalled
major-road crossing 60 m, a left turn at a major junction 30 m, and a change of
facility type 20 m.

**Search**: A* over edges (so transitions can be priced) with an estimate that
never overestimates, so results equal Dijkstra's. It returns the cheapest route
if it is at most 1.5× the shortest (`maximum_detour_factor`); otherwise it searches
again with a surcharge per metre, bisected to the smallest that fits, so a route
over the limit keeps as much of the preference as it can. A point over 300 m from
the network gets an error rather than a straight line across the gap. The
alternative is the cheapest route once the best route's edges cost 3× more; it is
dropped if it shares over 70 % of its length with the best route or exceeds the
detour limit. The page draws it in grey; click to switch.

**Directions** come from the route's own edges and way names, so they match the
line on the map. An unnamed path, cycleway or sidewalk is named after the street
it runs beside ("the cycleway along Riia"). Stretches under 20 m, and going straight
on along the same street or onto a way with no name, get no instruction.

**Travel time** (`time_minutes`, for a mostly e-bike fleet): 18 km/h, ×0.85 on
paths, at most 12 km/h on sidewalks, ×0.7 on rough surfaces, slower uphill,
plus 20 s per traffic light, 8 s per unsignalled major crossing and 5 s per
left turn. Routes also report the number of `traffic_lights`.

Keep factors non-negative (Dijkstra requires it) and within about one order of
magnitude of 1.0: with a cycleway factor of 0.05 the router zigzagged onto
every short cycleway fragment up to the detour limit.

**Route styles** (`ROUTE_STYLES` in `backend/models.py`, `style` in the API):
`RoutingPreferences.at_strength(s)` raises every factor above to the power `s`
and multiplies every junction cost, the uphill and the popularity weight by
`s`, so 0 is the shortest route and 1 the defaults. Direct is 0.25, Balanced
0.5, Quiet (default) 1. Styles share one router: `NetworkXRouter.with_preferences`
reprices the edges in a few seconds instead of building a router (~15 s).
Valhalla and BRouter keep their own profiles.

## Smart Bike trips

`/api/trip` (address mode, "Ride a Smart Bike" ticked) plans door to door:

1. **Stations** (`backend/trip.py`): of the three stations nearest the start
   that have a bike, and the three nearest the destination that take one
   (free dock or room in the station area), within 1.5 km, the pair with the
   quickest estimated trip: walking at 4.5 km/h and riding at the router's
   speed over 1.3× the straight-line distances, plus 1 minute to unlock and
   return. A return station with 2 bikes or fewer counts as 2 minutes quicker
   (`LOW_STOCK_BIKES`, `LOW_STOCK_BONUS_S`), so riders refill nearly empty
   stations when it costs them little; with live data on 2 Dec 2026 it changed
   the return station in 48 of 487 random trips. It never makes riding win over
   walking. If walking the whole way is quicker, it says so and routes a walk.
2. **Legs**: the walks are the shortest way on the router's graph (footways
   included; one-way streets are still one-way, a limitation), the ride uses
   the chosen engine and style, with its alternative.
3. **Availability** (`backend/availability.py`): live bikes and free docks from
   the official station API (`api.ratas.tartu.ee`, the same API the poller on
   branch `poller` records), fetched at most once a minute, matched to our
   stations by name, else the nearest within 100 m (109 of 110 match). If the
   API is down, stations count as usable and the page says availability is
   unknown. `/api/availability` lists it per station id. Forecast availability
   at the time of arrival (prediction branch) would plug in here.

## Evaluating route quality

```powershell
python -m backend.evaluate --pairs 100
```

Routes random station pairs 1–6 km apart with `networkx` (Quiet, the default),
`networkx_balanced`, `networkx_direct`, `networkx_no_gps`, `shortest` (all
factors neutral), `valhalla` and BRouter's `trekking` and
`fastbike-verylowtraffic` profiles (skipped if a server is not running). Every
route is matched to the router's graph every 10 m, so all engines are measured the
same way. Rows go to `data/evaluation/route_quality.csv`, the comparison with paired
differences and 95 % intervals to `data/evaluation/summary.md`. Routes over 5 % off
the network or beyond the 1.5× detour limit count as invalid and are left out.

Stress is the share of the route at Level of Traffic Stress 3–4 (Mekuria, Furth &
Nixon 2012, from OSM tags). Time uses one speed model for all engines. Means over
100 pairs the router was not tuned on (`--seed 2`):

| Engine | Valid | Detour | Time (min) | Stress | Major road | Unsignalled /km | Signals /km | Rough | Turns /km |
|---|---|---|---|---|---|---|---|---|---|
| networkx | 100 % | 1.17 | 16.7 | 3.4 % | 0.3 % | 0.51 | 0.60 | 3.1 % | 3.5 |
| networkx_balanced | 100 % | 1.08 | 15.7 | 4.0 % | 0.7 % | 0.49 | 0.80 | 2.3 % | 3.2 |
| networkx_direct | 100 % | 1.03 | 15.4 | 4.5 % | 1.1 % | 0.44 | 0.97 | 3.1 % | 3.2 |
| networkx_no_gps | 100 % | 1.15 | 16.6 | 2.7 % | 0.3 % | 0.51 | 0.60 | 4.0 % | 3.7 |
| shortest | 100 % | 1.00 | 15.5 | 26.9 % | 27.1 % | 0.22 | 1.20 | 3.4 % | 2.8 |
| valhalla | 99 % | 1.10 | 15.8 | 14.5 % | 14.6 % | 0.33 | 1.17 | 0.9 % | 2.6 |
| brouter_trekking | 99 % | 1.09 | 15.9 | 10.1 % | 8.6 % | 0.35 | 1.26 | 2.1 % | 2.6 |
| brouter_low_traffic | 97 % | 1.11 | 15.8 | 23.3 % | 18.9 % | 0.23 | 0.99 | 1.9 % | 2.1 |

NetworkX has by far the least traffic stress. In the Quiet style it pays for it:
compared with Valhalla, 6.7 points more detour (95 % interval 4.0–9.3), a minute
longer, 0.9 more turns per km and 0.17 more unsignalled crossings per km. The
lighter styles keep most of the gain without that price. Direct is shorter than
Valhalla (by 7.6 points, 5.8–9.4) and BRouter trekking (6.0, 4.6–7.6) and still has
less stress (by 10.0 points, 7.0–13.1, and 5.6, 3.6–7.8); Balanced is 2.8 points
(1.0–4.6) shorter than Valhalla, as long as BRouter trekking (1.2 points shorter,
−0.3 to 2.8), with 6–10 points less stress than either. Travel times do not differ
clearly. What they share with Quiet: about 0.1 more unsignalled major-road crossings
per km than Valhalla and BRouter, and fewer traffic lights. Popularity adds 2.6
points of detour (1.4–4.2) with no gain in stress, for slightly fewer rough
stretches and turns.

- 99.4% of ridden distance is within 15 m of a router-graph way (94.9%
  before footways were added to the graph), 0.5% where OSM has no way.
- Ridden ways missing from the router graph: 6.9 km (162 km before
  footways), mostly `service` roads (5.3 km), plus steps and footways with
  `bicycle=no`.

### How strong should preferences be?

```powershell
python -m backend.sensitivity --pairs 100
```

Routes the same pairs at strengths 0–1.5 of the default preferences and with one
preference at a time switched off, into `data/evaluation/sensitivity.{csv,md}` and
the chart `stress_vs_detour.svg` (with the other engines from `route_quality.csv`):

| Strength | Detour | Stress | Share of the default's stress reduction | Share of its detour |
|---|---|---|---|---|
| 0 (shortest) | 1.00 | 26.9 % | 0 | 0 |
| 0.25 (Direct) | 1.03 | 4.5 % | 95 % | 16 % |
| 0.5 (Balanced) | 1.08 | 4.0 % | 97 % | 46 % |
| 0.75 | 1.12 | 3.9 % | 98 % | 69 % |
| 1 (Quiet, default) | 1.17 | 3.4 % | 100 % | 100 % |
| 1.5 | 1.22 | 3.4 % | 100 % | 128 % |

Nearly all of the reduction in stress comes from the first few percent of detour;
the rest of the default's detour buys a little more car-free riding (37 % → 50 %),
fewer sidewalks (8 % → 3.5 %) and fewer traffic lights (0.97 → 0.60 per km). On 100
other pairs (`--seed 3`) Direct gave 92 % of the reduction for 18 % of the detour.
Quiet stays the default until riders say what they prefer.

Switching one preference off (paired differences from the default):

- **Major-road penalty** matters most: without it stress more than doubles
  (+4.3 points, 3.1–5.7).
- **Cycleway, lane and path bonuses** cost 7.6 points of detour for 1.3 points less
  stress (0.6–2.2) and twice the car-free riding.
- **Junction costs** cost 6.1 points of detour and halve the traffic lights (1.14 →
  0.60 per km), but add unsignalled crossings (0.41 → 0.51 per km).
- **Hills** change nothing at the default weight (identical routes): the uphill
  factor `1 + g` adds 5 % on a 5 % grade, while the length-weighted mean grade is
  0.4 %. Ten times the weight saves 1.6 m of climbing per route (0.8–2.4) without a
  clear detour. With 92 % of trips between two different stations on e-bikes,
  that may be right (see trip patterns).
- Sidewalk, speed-limit, cobblestone and facility-change costs each move detour or
  stress by under a point.

Limits: a junction passed while riding on a major road is not counted as a
crossing (stress covers that riding), which flatters engines using major roads.

### Should the router use GPS popularity?

The table shows what popularity costs; only real trips can show what it gains. With
the raw GPS data in `data/raw/` (see below):

```powershell
python -m backend.validate_gps --months 202509 202511
```

This builds the popularity layer without those months (once), routes a sample of
their trips with every engine and writes how much each route overlaps the rider's
track, compared with `networkx_no_gps`, to `data/evaluation/gps_overlap.md`. Only
aggregates are written. Over 1,000 trips from September and November 2025:

| Engine | Mean overlap | Difference from `networkx_no_gps` (95 % interval) |
|---|---|---|
| networkx | 0.483 | +0.023 (+0.015 to +0.030) |
| networkx_balanced | 0.516 | +0.056 (+0.044 to +0.068) |
| networkx_direct | 0.546 | +0.085 (+0.069 to +0.101) |
| networkx_no_gps | 0.460 | |
| shortest | 0.537 | +0.077 (+0.054 to +0.100) |
| valhalla | 0.471 | +0.010 (-0.009 to +0.030) |
| brouter_trekking | 0.510 | +0.049 (+0.031 to +0.068) |
| brouter_low_traffic | 0.449 | -0.012 (-0.031 to +0.008) |

Popularity stays on: it brings routes a little closer to real trips at the price of
about 100 m on a typical route, with no change in travel time. `popularity_weight = 0`
turns it off. Overlap is evidence rather than the goal: riders also follow habit,
92 % of trips between two different stations are on e-bikes, and at 20 m it cannot
tell a road from a track beside it, which favours `shortest`. Direct matches riders
at least as well as `shortest` (0.546 vs 0.537, intervals overlapping) with a tenth
of its stress.

The same run compares riders with the routes on the same trips (`gps_overlap.md`):

| | Median detour | Within 1.2× | Near a major road (25 m) | Stress 3–4 |
|---|---|---|---|---|
| rider | 1.04 | 92 % | 51 % | 8.9 % |
| networkx (Quiet) | 1.11 | 77 % | 34 % | 2.0 % |
| networkx_balanced | 1.05 | 97 % | 37 % | 2.4 % |
| networkx_direct | 1.02 | 100 % | 41 % | 2.5 % |
| shortest | 1.00 | 100 % | 51 % | 23.5 % |
| valhalla | 1.10 | 78 % | 49 % | 16.3 % |
| brouter_trekking | 1.07 | 90 % | 51 % | 10.8 % |

Riders detour about as much as Balanced, and stay as close to major roads as the
shortest route does: they take the direct corridor, mostly on the cycle tracks beside
the roads (their stress is a third of `shortest`'s). Their detour is underestimated
(GPS points every ~10 s cut corners) and their stress is uncertain (a point on a
track beside a road can match the road). The 1.6× track filter leaves out 11 % of
trips; with it raised to 2.5× (`--max-track-detour 2.5 --out ...`; checked once on
1,200 trips, not committed) popularity still gained +0.024 overlap and `shortest`
still matched riders better than Quiet (0.505 vs 0.448).

## Trip patterns

```powershell
python -m backend.trip_patterns
```

Aggregates from the 2025 trip export (cleaned as on branch `prediction`; its times
are UTC+2 all year) into `data/evaluation/trip_patterns.md`:

- **Seasons and hours**: September has 22× February's trips (103k vs 4.7k); working
  days peak at 16–17 h, with a smaller 8 h peak.
- **E-bikes flatten the city**: between stations more than 15 m apart in height,
  33 % of regular-bike trips go uphill, 49 % of e-bike trips. Uphill, regular bikes
  slow from 13.3 to 10.5 km/h, e-bikes only from 15.2 to 14.5.
- **Tidal flow**: stations gaining bikes in the morning lose them in the afternoon
  (correlation −0.74 across stations; W. Ostwaldi +5.0 and −4.9 bikes per working
  day, by trip start time).
- **Concentration**: the busiest 53 km (6 %) of ridden ways carry half of the
  trip-kilometres; cycle infrastructure is 16 % of the ridden length and 52 % of the
  trip-kilometres.

## GPS traces vs OSM

Compares where Smart Bike riders ride with OSM and the router's graph, to find
ways riders use that the router lacks and to give the router a popularity
signal. The raw data is private and stays in `data/raw/` (gitignored).

```powershell
# Monthly locations_2025MM.csv files (from "Locations 2025.zip") in data/raw/Locations/.
# 22 files, 16 GB: ~15 min and 2.5 GB of memory, read in chunks.
python -m backend.gps_coverage --locations data/raw/Locations --routes data/raw/Routes/routes_2025.csv
python -m backend.gps_coverage --from-cache   # rebuild the layers without the raw data (~15 s)
```

`--routes` is optional and drops aborted rentals (length 0 or under 2 minutes).
The map is at <http://127.0.0.1:8000/coverage.html>. Pipeline, gap groups,
decisions and debugging notes: [docs/gps-coverage.md](docs/gps-coverage.md).

Trips are cleaned, trimmed by 50 m at each end and rasterised onto a 10 m grid;
only cells with ≥ 10 trips and ≥ 5 riders are exported (`--min-trips`,
`--min-users`). The outputs in `data/gps_coverage/` (`cells`, `edges`,
`candidates`, `gps_ways` and `summary.json`, served at `/api/coverage/{layer}`)
hold only these privacy-filtered counts and are committed.

`gps_ways.geojson` has one row per ridden OSM way: `way_id`, `trips` (median
Smart Bike trips in 2025), `in_bike_graph`, and for ways missing from the
router graph a `gap_group` (`separate`, `partly`, `alongside`). The router
joins `trips` onto edges by way id (`backend/gps_layer.py`) for the popularity
factor: `p` grows logarithmically from 0 at 10 trips to 1 at 5,000, and
`popularity_weight = 0` turns it off. `in_bike_graph` uses a copy of
`BIKE_FILTER`; if the filter changes, update `in_router_network()` and run
`--from-cache --refresh-osm`.

**Results (2025)**: GPS tracks of the trips kept by the `--routes` filter
(660,556 of the 746,814 trip records in `routes_2025.csv`; the GPS files miss
the first part of October, so those trips have no track). 94.8 % of
ridden distance is on router-graph ways, 4.6 % on other OSM ways (mostly
footways), 0.6 % where OSM has no way. Ridden ways missing from the graph:
162 km, of which 71 km are real gaps (`separate` + `partly`) and 91 km
sidewalks alongside router ways. Counts are Smart Bike trips only. Check
candidates on the ground before editing OSM, and never upload the traces.

## Demand prediction

Hourly pickups and returns per station, forecast 1–24 h ahead with LightGBM and
compared against simple baselines. Needs the private trip export. Method,
commands and results: [docs/prediction.md](docs/prediction.md).

```bash
python -m pip install -r requirements-prediction.txt
python -m prediction.trips --routes ../Routes/routes_2025.csv
python -m prediction.demand
python -m prediction.weather
python -m prediction.evaluate
```
