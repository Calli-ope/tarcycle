## Overlap with 1000 held-out trips

Trips 1-6 km apart whose track is at most 1.6x the straight line.

| | mean overlap | median overlap | difference from networkx_no_gps |
|---|---|---|---|
| networkx | 0.483 | 0.46 | +0.023 [+0.015, +0.030] |
| networkx_balanced | 0.516 | 0.511 | +0.056 [+0.044, +0.068] |
| networkx_direct | 0.546 | 0.559 | +0.085 [+0.069, +0.101] |
| networkx_no_gps | 0.46 | 0.437 | - |
| shortest | 0.537 | 0.548 | +0.077 [+0.054, +0.100] |
| valhalla | 0.471 | 0.44 | +0.010 [-0.009, +0.030] |
| brouter_trekking | 0.51 | 0.503 | +0.049 [+0.031, +0.068] |
| brouter_low_traffic | 0.449 | 0.425 | -0.012 [-0.031, +0.008] |

## Riders and routes on the same 1000 trips

Detour against the shortest route; near major road: share within 25 m of one; stress: share at traffic stress 3-4 (GPS tracks matched to the nearest way, so a rider on a track beside a road can count as on the road).

| | median detour | within 1.2x | near major road | stress 3-4 |
|---|---|---|---|---|
| rider | 1.04 | 0.917 | 0.511 | 0.0894 |
| networkx | 1.11 | 0.772 | 0.341 | 0.0202 |
| networkx_balanced | 1.05 | 0.967 | 0.371 | 0.0241 |
| networkx_direct | 1.02 | 0.999 | 0.412 | 0.025 |
| networkx_no_gps | 1.11 | 0.787 | 0.324 | 0.0208 |
| shortest | 1 | 1 | 0.514 | 0.235 |
| valhalla | 1.1 | 0.775 | 0.492 | 0.163 |
| brouter_trekking | 1.07 | 0.901 | 0.507 | 0.108 |
| brouter_low_traffic | 1.08 | 0.831 | 0.432 | 0.214 |
