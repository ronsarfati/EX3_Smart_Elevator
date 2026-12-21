# Experiment summary (Ariel Tower, 20 seeds per cell)

## Mean total time (s), mean over 20 seeds

| Profile | Load | Requests | cost | round_robin | nearest |
| --- | --- | --- | --- | --- | --- |
| up_peak | light | 40 | 48.43 | 56.69 | 80.29 |
| up_peak | heavy | 150 | 161.20 | 187.27 | 208.68 |
| down_peak | light | 40 | 50.96 | 59.58 | 93.21 |
| down_peak | heavy | 150 | 154.85 | 182.76 | 186.45 |
| lunch | light | 40 | 47.94 | 53.72 | 63.40 |
| lunch | heavy | 150 | 128.66 | 172.92 | 187.14 |
| interfloor | light | 40 | 87.01 | 91.98 | 98.05 |
| interfloor | heavy | 150 | 325.38 | 339.33 | 347.73 |

## Paired differences (baseline - cost, s, 95 % interval)

A positive difference means the main method is faster; the verdict follows the interval.

| Profile | Load | round_robin - cost | nearest - cost |
| --- | --- | --- | --- |
| up_peak | light | +8.26 [+5.97, +10.56] (cost faster) | +31.86 [+28.51, +35.21] (cost faster) |
| up_peak | heavy | +26.07 [+19.04, +33.10] (cost faster) | +47.48 [+40.38, +54.58] (cost faster) |
| down_peak | light | +8.62 [+6.62, +10.62] (cost faster) | +42.25 [+35.83, +48.66] (cost faster) |
| down_peak | heavy | +27.91 [+19.90, +35.92] (cost faster) | +31.60 [+22.00, +41.20] (cost faster) |
| lunch | light | +5.78 [+3.94, +7.62] (cost faster) | +15.46 [+11.33, +19.58] (cost faster) |
| lunch | heavy | +44.25 [+38.91, +49.60] (cost faster) | +58.48 [+51.71, +65.24] (cost faster) |
| interfloor | light | +4.96 [+2.40, +7.52] (cost faster) | +11.04 [+7.94, +14.14] (cost faster) |
| interfloor | heavy | +13.95 [+7.54, +20.37] (cost faster) | +22.35 [+11.06, +33.64] (cost faster) |

## Secondary metrics (mean over seeds)

| Profile | Load | Method | Mean wait (s) | Mean ride (s) | P95 total (s) | Max total (s) | Stops | Retries | Max retries per passenger | Passengers with retries |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| up_peak | light | cost | 22.25 | 26.18 | 88.36 | 104.23 | 62.1 | 0.00 | 0.00 | 0.00 |
| up_peak | light | round_robin | 27.93 | 28.76 | 107.73 | 130.54 | 62.1 | 0.00 | 0.00 | 0.00 |
| up_peak | light | nearest | 36.89 | 43.39 | 154.20 | 179.45 | 52.4 | 0.00 | 0.00 | 0.00 |
| up_peak | heavy | cost | 99.51 | 61.69 | 341.92 | 395.17 | 128.1 | 85.40 | 3.20 | 41.05 |
| up_peak | heavy | round_robin | 124.92 | 62.35 | 405.63 | 460.14 | 132.4 | 126.85 | 4.00 | 51.10 |
| up_peak | heavy | nearest | 144.01 | 64.67 | 442.17 | 503.38 | 131.8 | 152.85 | 4.40 | 56.60 |
| down_peak | light | cost | 27.89 | 23.07 | 92.97 | 111.97 | 62.1 | 0.00 | 0.00 | 0.00 |
| down_peak | light | round_robin | 34.17 | 25.41 | 116.29 | 140.23 | 60.8 | 0.00 | 0.00 | 0.00 |
| down_peak | light | nearest | 56.00 | 37.21 | 170.84 | 192.42 | 48.8 | 0.10 | 0.10 | 0.10 |
| down_peak | heavy | cost | 105.55 | 49.30 | 411.46 | 607.10 | 106.2 | 37.55 | 3.00 | 21.35 |
| down_peak | heavy | round_robin | 129.36 | 53.40 | 512.13 | 701.14 | 104.7 | 57.10 | 3.55 | 30.75 |
| down_peak | heavy | nearest | 132.78 | 53.68 | 525.91 | 681.78 | 105.3 | 60.95 | 3.60 | 32.45 |
| lunch | light | cost | 24.99 | 22.95 | 91.51 | 115.42 | 62.8 | 0.00 | 0.00 | 0.00 |
| lunch | light | round_robin | 28.34 | 25.38 | 112.11 | 132.22 | 62.0 | 0.00 | 0.00 | 0.00 |
| lunch | light | nearest | 33.10 | 30.30 | 132.26 | 158.04 | 57.9 | 0.00 | 0.00 | 0.00 |
| lunch | heavy | cost | 69.81 | 58.85 | 267.85 | 366.98 | 118.8 | 8.75 | 1.20 | 7.10 |
| lunch | heavy | round_robin | 104.25 | 68.67 | 405.66 | 601.05 | 117.7 | 32.85 | 2.40 | 23.35 |
| lunch | heavy | nearest | 115.53 | 71.62 | 434.14 | 618.99 | 119.0 | 42.75 | 2.60 | 28.55 |
| interfloor | light | cost | 51.00 | 36.01 | 179.69 | 209.59 | 65.5 | 0.00 | 0.00 | 0.00 |
| interfloor | light | round_robin | 54.18 | 37.79 | 186.82 | 212.19 | 64.7 | 0.00 | 0.00 | 0.00 |
| interfloor | light | nearest | 57.92 | 40.13 | 192.99 | 221.42 | 63.4 | 0.00 | 0.00 | 0.00 |
| interfloor | heavy | cost | 234.47 | 90.91 | 795.65 | 1012.47 | 146.3 | 101.55 | 4.25 | 51.90 |
| interfloor | heavy | round_robin | 246.78 | 92.55 | 817.28 | 1017.90 | 147.1 | 107.40 | 4.50 | 53.45 |
| interfloor | heavy | nearest | 254.36 | 93.37 | 841.34 | 1044.47 | 144.6 | 113.35 | 4.50 | 55.40 |
