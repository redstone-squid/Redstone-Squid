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

## CES fit to all measured doors

![All 112 measured doors with their fitted CES curve and observed frontier](3x3-ces-all-doors.png)

Fit `A [α (V_min/V)^ρ + (1 − α) (T_min/T)^ρ]^(1/ρ) = 1`
to all 112 doors with both measurements. The right-hand side fixes the
output at one working 3×3 door. The fit minimizes squared residuals in
log opening time, giving each door equal weight. The remaining 401
catalogue configurations lack a usable coordinate pair or confirmed
membership at this opening.

The unit-output equation identifies the two combined coefficients
`A^ρ α V_min^ρ` and `A^ρ (1 − α) T_min^ρ` and the exponent `ρ`.
To report `A` and `α`, fix the reference values at the measured minima
of 56 blocks and 5 game ticks. The references come from different doors.

| Parameter | Estimate |
| --- | ---: |
| A | 2.537 |
| α | 0.0882 |
| ρ | 2.608 |
| Elasticity in volume and time, 1 / (1 + ρ) | 0.277 |

The approximate 95% profile interval for `ρ` is 1.336–4.429, equivalent
to 0.184–0.428 for the elasticity. This uses the residual F threshold
with 109 residual degrees of freedom and assumes independent,
equal-variance errors in log opening time.

The fitted curve predicts about 2,399 ticks at 56 blocks, 20.4 ticks
at 63 blocks, and 12.5 ticks at 180 blocks. The abrupt drop is driven by
the recorded 2,400-tick point. With that one door removed, the 95%
profile set also admits a constant opening-time curve, so the remaining
doors provide little evidence for a particular curvature.
