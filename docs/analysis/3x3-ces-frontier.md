# CES fit for the 3×3 door frontier

![Measured configurations, observed frontier, and two CES fits](3x3-ces-frontier.png)

The all-time Regular Java catalogue lookup on 2026-12-03 returned 513
configurations for a 3×3×1 opening. Of these, 112 had confirmed opening
membership, known build volume, and a recorded normal opening time. Each
configuration contributes its fastest recorded normal opening variant. The
frontier keeps a point each time opening latency strictly improves as
volume increases. The catalogue can also distinguish doors at the same
opening latency by their other timing measurements.

| Volume (blocks) | Opening time (game ticks) |
| ---: | ---: |
| 56 | 2,400 |
| 63 | 46 |
| 72 | 12 |
| 99 | 8 |
| 144 | 6 |
| 180 | 5 |

Fit the CES isoquant `(V_min / V)^p + (T_min / T)^p = 1` by minimizing
squared residuals in log opening time. Here `V` is build volume and `T`
is opening latency. This parameterization has CES exponent `−p` and
elasticity `1 / (1 + p)`. All three fitted parameters are positive,
with `V_min` below the smallest fitted volume. Curves span the observed
volumes used in each fit.

| Frontier points used | V_min (blocks) | T_min (game ticks) | p | Elasticity |
| --- | ---: | ---: | ---: | ---: |
| All six measured points | 55.86 | 3.00 | 0.909 | 0.524 |
| Five points, omitting 56 blocks / 2,400 ticks | 61.92 | 4.82 | 1.598 | 0.385 |

The recorded 2,400-tick point materially changes the curve. Treat its
elasticity and asymptotes as descriptive fit parameters. The 55-block
door lacks opening timing, and the 3-tick door lacks volume, so neither
can supply a coordinate pair.

The data came from the Docker-backed catalogue's
`POST /v1/records/lookup` endpoint with
`{"opening":[3,3,1],"criterion":"frontier","type_ids":[1]}`.
