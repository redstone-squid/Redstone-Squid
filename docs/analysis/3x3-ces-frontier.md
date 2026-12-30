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
`{"opening":[3,3,1],"criterion":"frontier","pattern_ids":[1]}`.

## CES fit excluding the 2,400-tick door

![The remaining 111 measured doors, their fitted CES curve, and their observed frontier](3x3-ces-all-doors.png)

Fit `A [α (V_min/V)^ρ + (1 − α) (T_min/T)^ρ]^(1/ρ) = 1`
after excluding build 5688, the 56-block door recorded at 2,400 game
ticks. The right-hand side fixes output at one working 3×3 door. The fit
minimizes squared residuals in log opening time, giving each of the
111 remaining measured doors equal weight.

The unit-output equation identifies the combined coefficients
`A^ρ α V_min^ρ` and `A^ρ (1 − α) T_min^ρ` and the exponent `ρ` when
the curve has measurable curvature. To report `A` and `α`, fix the
reference values at the remaining measured minima of 63 blocks and
5 game ticks. The references come from different doors.

| Parameter | Estimate |
| --- | ---: |
| A | 2.472 |
| α | 0.02675 |
| ρ | 3.995 |
| Elasticity in volume and time, 1 / (1 + ρ) | 0.200 |

The curve predicts 46.2 ticks at 63 blocks, 15.3 ticks at 72 blocks,
and 12.3 ticks at 180 blocks. It explains about 2.2% of the variation
in log opening time. A constant opening-time curve of 12.5 ticks falls
inside the approximate 95% profile confidence set. Since any `ρ` can
approach that constant curve as `α` approaches zero, the data give no
bounded 95% profile interval for `ρ`.

## Reverse min–max scaling

![Measured doors and the CES fit on reverse min–max axes](3x3-ces-normalized.png)

For the same 111 doors, use `X = (5733 − V) / (5733 − 63)` and
`Y = (540 − T) / (540 − 5)`. A value of 1 represents the smallest
volume or fastest opening, and 0 represents the largest or slowest.
Fit `A [α X^ρ + (1 − α) Y^ρ]^(1/ρ) = 1` with positive `ρ` so
the CES expression is defined at the zero endpoints.

Solve the equation for predicted `Y` at each observed `X`, convert
it to game ticks, and use nonlinear least squares to minimize the
sum of squared log-time residuals. The optimizer starts at several
values of the parameters and constrains predicted `Y` to [0, 1]
over the observed volume range. Using the same residuals as in
the previous fit makes the prediction errors comparable.

The estimates are `A = 1.0140`, `α = 0.0509`, and `ρ ≈ 214`.
The curve predicts about 46 ticks at 63 blocks, 15.3 ticks at 72 blocks,
and 12.3 ticks at 180 blocks. It explains 2.17% of the variation in log
opening time, compared with 2.16% for the preceding fit. A flat curve
still falls within the approximate 95% profile confidence set, so the
large exponent gives little evidence of a well-determined tradeoff.
The exponent here applies to the normalized coordinates.
