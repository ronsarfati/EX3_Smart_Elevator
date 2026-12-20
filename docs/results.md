# Results (To Do 12)

> **Status: results pending.** The simulator and the experiment command are being implemented. This file
> fixes the experiment plan in advance (D12); every figure will be produced by the command shown below and
> copied from `results/summary.md`.

`R<n>`: [`requirements.md`](requirements.md); `D<n>`: [`decisions.md`](decisions.md).

## 1. Experiment plan (D12)

| Factor | Values |
|---|---|
| Building | contract example ([`contract/example.config.json`](contract/example.config.json)) |
| Allocation methods | `cost` (main, D3), `round_robin`, `nearest` (baselines, D22) |
| Traffic profiles | `up_peak`, `down_peak`, `lunch`, `interfloor` (D19) |
| Loads | `light` = 40 requests in 600 s, `heavy` = 150 requests in 600 s (design §5.6, C8), fixed before looking at any ranking |
| Seeds | 20 per (profile, load) |
| Runs | 3 × 4 × 2 × 20 = 480 |

Every method of a given seed receives exactly the same requests and boarding draws (paired design, D20).

**Main metric**: mean total time per passenger (call → arrival, R4, R63).
**Also reported**: mean wait, 95th percentile and maximum of total time, number of stops, retries (D12).
**Comparison**: for each (profile, load) and baseline, the mean paired difference
`baseline − cost` over the 20 seeds with a 95 % confidence interval (design §2.14). Cases where a baseline wins
are reported, not hidden.

Command:
```
python -m elevator compare --config configs/example.config.json --traffic-dir configs/traffic --seeds 20 --out results/
```
Outputs: `results/compare.csv` (one row per run), `results/summary.json`, `results/summary.md`.

## 2. Mean total time (s), mean over 20 seeds

| Profile | Load | cost | round_robin | nearest |
|---|---|---|---|---|
| up_peak | light | pending | pending | pending |
| up_peak | heavy | pending | pending | pending |
| down_peak | light | pending | pending | pending |
| down_peak | heavy | pending | pending | pending |
| lunch | light | pending | pending | pending |
| lunch | heavy | pending | pending | pending |
| interfloor | light | pending | pending | pending |
| interfloor | heavy | pending | pending | pending |

## 3. Paired differences (baseline − cost, s, 95 % interval)

| Profile | Load | round_robin − cost | nearest − cost |
|---|---|---|---|
| (8 rows) | | pending | pending |

## 4. Secondary metrics

Mean wait, 95th percentile, maximum, stops, retries per cell: pending.

## 5. ESP32 link

| Measure | Value | Source |
|---|---|---|
| Board model | pending | D28 |
| Equivalence on recorded sequences (Python vs board) | pending | `tests/link/test_board_replay.py` |
| Mean / max round-trip time (target < 500 ms, D10) | pending | `run --esp`, `metrics.json` (`rtt_ms_mean`, `rtt_ms_max`) |
| Decision mismatches ESP vs PC | pending | `metrics.json` (`mismatches`) |
| Fallback test (board unplugged) | pending | manual, T21 |

## 6. Conclusion

Pending the results above.
