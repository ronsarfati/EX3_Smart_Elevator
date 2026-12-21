# Results (To Do 12)

Every figure below is copied from files produced by the commands shown; nothing is typed by hand.
`R<n>`: [`requirements.md`](requirements.md); `D<n>`: [`decisions.md`](decisions.md).

## 1. Setup (D12)

| Factor | Values |
|---|---|
| Building | contract example "Ariel Tower" ([`contract/example.config.json`](contract/example.config.json)): floors −2 to 20, two cars. E1 serves every floor (13 persons); E2 serves floors 0 and 10-20 (20 persons) |
| Allocation methods | `cost` (main, least added total time, D3), `round_robin` and `nearest` (baselines, D22) |
| Traffic profiles | `up_peak`, `down_peak`, `lunch`, `interfloor` (D19) |
| Loads | `light` = 40 requests in 600 s, `heavy` = 150 requests in 600 s (design §5.6, C8), fixed before any ranking was seen |
| Seeds | 1 to 20 per (profile, load) |
| Runs | 3 methods × 4 profiles × 2 loads × 20 seeds = **480** (`results/compare.csv`: 480 rows) |

Paired design (D20): for a given seed, the three methods receive exactly the same requests and the same boarding
draws, so a difference between methods comes from the allocation rule only. The three methods also share the
capacity filter (D17) and the stop order (D7).

**Main metric**: mean total time per passenger, from the first `ASSIGN` to the final `DROPOFF` (R4, R63).
**Comparison**: for each (profile, load) and baseline, the mean over the 20 seeds of
`mean_total(baseline) − mean_total(cost)`, with a 95 % confidence interval (Student t, design §2.14).

Command (produces `results/compare.csv`, `results/summary.json`, `results/summary.md`):
```
python3 -m elevator compare --config configs/example.config.json --traffic-dir configs/traffic --seeds 20 --out results/
```

## 2. Mean total time (s), mean over 20 seeds

Source: [`../results/summary.md`](../results/summary.md). Lower is better. The last two columns give how much
shorter the `cost` time is, relative to each baseline.

| Profile | Load | cost | round_robin | nearest | cost vs round_robin | cost vs nearest |
|---|---|---|---|---|---|---|
| up_peak | light | **48.43** | 56.69 | 80.29 | −14.6 % | −39.7 % |
| up_peak | heavy | **161.20** | 187.27 | 208.68 | −13.9 % | −22.8 % |
| down_peak | light | **50.96** | 59.58 | 93.21 | −14.5 % | −45.3 % |
| down_peak | heavy | **154.85** | 182.76 | 186.45 | −15.3 % | −16.9 % |
| lunch | light | **47.94** | 53.72 | 63.40 | −10.8 % | −24.4 % |
| lunch | heavy | **128.66** | 172.92 | 187.14 | −25.6 % | −31.2 % |
| interfloor | light | **87.01** | 91.98 | 98.05 | −5.4 % | −11.3 % |
| interfloor | heavy | **325.38** | 339.33 | 347.73 | −4.1 % | −6.4 % |

## 3. Paired differences (baseline − cost, s, 95 % interval)

A positive value means `cost` is faster. Source: `results/summary.md`.

| Profile | Load | round_robin − cost | nearest − cost |
|---|---|---|---|
| up_peak | light | +8.26 [+5.97, +10.56] | +31.86 [+28.51, +35.21] |
| up_peak | heavy | +26.07 [+19.04, +33.10] | +47.48 [+40.38, +54.58] |
| down_peak | light | +8.62 [+6.62, +10.62] | +42.25 [+35.83, +48.66] |
| down_peak | heavy | +27.91 [+19.90, +35.92] | +31.60 [+22.00, +41.20] |
| lunch | light | +5.78 [+3.94, +7.62] | +15.46 [+11.33, +19.58] |
| lunch | heavy | +44.25 [+38.91, +49.60] | +58.48 [+51.71, +65.24] |
| interfloor | light | +4.96 [+2.40, +7.52] | +11.04 [+7.94, +14.14] |
| interfloor | heavy | +13.95 [+7.54, +20.37] | +22.35 [+11.06, +33.64] |

**All 16 comparisons favour `cost`, and no interval contains zero.** The smallest gain is +4.96 s
(interfloor, light, against round robin); the largest is +58.48 s (lunch, heavy, against nearest).
No case was found where a baseline wins (D12 required such cases to be reported).

## 4. Secondary metrics

Full table (mean wait, mean ride, 95th percentile and maximum of total time, stops, refusals for every cell and
method): [`../results/summary.md`](../results/summary.md), section "Secondary metrics". Main observations:

- **Wait and ride both improve.** Example, up_peak light: wait 22.25 s (cost) vs 27.93 s (round robin) and
  36.89 s (nearest); ride 26.18 s vs 28.76 s and 43.39 s. The cost function counts the delay a new passenger adds
  to those already assigned (annex C), so it also protects ride time.
- **Unfairness also drops.** The 95th percentile and the maximum of total time are lowest with `cost` in every
  cell (example, lunch heavy: p95 267.85 s vs 405.66 s and 434.14 s), although they are not optimized (D12).
- **Fewer stops is not the goal.** `nearest` makes the fewest stops under light load (52.4 vs 62.1 for cost,
  up_peak light) but has the longest times: it piles passengers onto the closest car while the other one waits.
  `cost` and `round_robin` make about the same number of stops.
- **Interfloor traffic gains least** (−4 % to −11 %): without a lobby, fewer passengers share a source floor, so
  grouping (R28) has less to work with.

### 4.1 Heavy load is a stress test (saturation)

With two cars, 150 requests in 600 s is more than the building can carry: queues grow during the whole run and
full cars refuse passengers (D8). The heavy results therefore describe an **overloaded** building, not normal
operation. Mean total time reaches 128.66 to 325.38 s with `cost`, and the worst passenger of an interfloor
heavy run waits about 1000 s for every method (max total 1012.47 s for cost, 1044.47 s for nearest).

Refusals (mean over the 20 seeds, per run of 150 passengers; D8 refinement: counted, never aborted):

| Profile (heavy) | Method | Refusals | Passengers refused at least once | Max refusals for one passenger |
|---|---|---|---|---|
| up_peak | cost / round_robin / nearest | 85.40 / 126.85 / 152.85 | 41.05 / 51.10 / 56.60 | 3.20 / 4.00 / 4.40 |
| down_peak | cost / round_robin / nearest | 37.55 / 57.10 / 60.95 | 21.35 / 30.75 / 32.45 | 3.00 / 3.55 / 3.60 |
| lunch | cost / round_robin / nearest | 8.75 / 32.85 / 42.75 | 7.10 / 23.35 / 28.55 | 1.20 / 2.40 / 2.60 |
| interfloor | cost / round_robin / nearest | 101.55 / 107.40 / 113.35 | 51.90 / 53.45 / 55.40 | 4.25 / 4.50 / 4.50 |

Under light load there are no refusals, except a single one in one `nearest` run (down_peak light: mean 0.10
over 20 seeds). A refused passenger's time still counts from the original call (D8), so refusals penalize the
method that causes them.

## 5. Python / C++ equivalence (D1, D16, D30)

The allocation algorithm exists twice: Python (simulator) and C++ (`cpp/ElevatorCore`, run on the PC by
`alloc_cli` and on the ESP32). The tests in [`../tests/equivalence/`](../tests/equivalence/) replay recorded
message sequences on both and compare, after every message, the motion tables, each decision (chosen car,
overflow flag, and for every car the cost, distance, arrival estimate and planned queue) and every car model.

| Test | Volume | Result |
|---|---|---|
| Recorded grid (`test_cpp_sequences.py`): 3 configurations × traffic files × 3 methods × seeds 101, 202, 303 | 180 sequences, 22 541 decisions (10 636 with overflow, 7 421 retry requests), 38 511 state messages | 0 difference |
| Same, with the "door blocked" button pressed repeatedly | 6 runs | 0 difference |
| Random buildings (`test_cpp_random_equivalence.py`) | 90 random building and traffic scenarios (the three methods in rotation), 12 tall buildings (up to 200 floors), 15 with door holds | 0 difference |
| Stop planner alone (`test_cpp_planner.py`) | annex A table + 500 seeded random inputs | 0 difference |
| Sanitizers | `alloc_cli` rebuilt with `-fsanitize=address,undefined`, replays and hostile inputs | no report |

The grid volumes were counted by re-recording the grid of `test_cpp_sequences.py` with its own helpers
(`record_run`); the test itself asserts more than 10 000 decisions and more than 10 000 state messages.

## 6. ESP32 hardware test (To Do 11)

| Item | Value |
|---|---|
| Board | Waveshare ESP32-C6-Zero (ESP32-C6), firmware [`../firmware/elevator_esp32/`](../firmware/elevator_esp32/) |
| Network | the board's own WiFi access point, HTTP server at `192.168.4.1:80` (D11); no Internet used |
| Run | example building, `cost` method, 50 requests (default traffic `up_peak`, seed 42, C8) |
| Answers from the board | **50 / 50**, fallback never triggered (`mode` `esp`, `fallback_reason` null) |
| Mismatches with the PC copy run in parallel (D10) | **0** |
| `output.csv` with the board vs PC-only run | **byte-identical** (`cmp`) |
| Round-trip time (PC → board → PC) | mean **20.4 ms**, max **110.3 ms** (target < 500 ms, D10) |
| Board counters (`GET /status` after the run) | `requests` 50, `states` 142, `duplicates` 0, `errors` 0, `queue_mismatches` 0, `persons_mismatches` 0 |
| Run metrics (identical in both runs) | mean total 47.941 s, mean wait 21.590 s, mean ride 26.351 s, 72 stops, 0 refusals |

Files: [`../results/board_test/esp/metrics.json`](../results/board_test/esp/metrics.json) (with the link
statistics `answers`, `mismatches`, `rtt_ms_mean`, `rtt_ms_max`),
[`../results/board_test/pc/metrics.json`](../results/board_test/pc/metrics.json), the two `output.csv` files, and
the console log [`../results/board_test/journal.txt`](../results/board_test/journal.txt) (section titles in
French), which contains the `/status` replies before and after the run.

How to reproduce (board flashed as in [`../firmware/README.md`](../firmware/README.md), laptop joined to the
board's access point):
```
curl -s http://192.168.4.1/status
python3 -m elevator generate --config configs/example.config.json --out results/board_test/requests.csv
python3 -m elevator run --config configs/example.config.json --requests results/board_test/requests.csv \
        --out results/board_test/esp/output.csv --esp 192.168.4.1
python3 -m elevator run --config configs/example.config.json --requests results/board_test/requests.csv \
        --out results/board_test/pc/output.csv
cmp results/board_test/esp/output.csv results/board_test/pc/output.csv && echo identical
curl -s http://192.168.4.1/status
```
`run` writes `metrics.json` next to each `output.csv`. The fallback to the PC (no answer within 1 s plus one
retry) is covered by the automated link tests with the fake ESP (`tests/link/test_esp_allocator.py`); it was
not part of the recorded board run.

The same checks are also automated in `tests/link/test_board_replay.py` (`BoardDriver`, skipped unless
`ESP_ADDR` is set; [`testing.md`](testing.md) §2.4). They were added after the recorded board run and have been
run against the fake ESP only; the real-board evidence is the recorded run above.

## 7. Limits

- **Greedy and online.** Each call is assigned once, to the car with the least added time for the passengers
  known at that moment (annex C). Future calls are unknown (R3), so this is not a global optimum.
- **One building.** All figures come from the contract example (two cars; E2 serves only floors 0 and 10-20).
  Other buildings may rank the methods differently.
- **Heavy load is beyond capacity** (§4.1): it tests robustness, not normal service. Under saturation the cost
  estimates are optimistic (D17): when every car would be overfull, the method still estimates arrivals as if
  the passenger could board (overflow decision), so later refusals are not in the cost.
- **Simulated model only.** Motion without randomness, mean boarding time inside the algorithm, constant 75 kg
  per passenger (D18), simulated sensors (D6, D9). Nothing was measured on a real elevator.
- **Board test scope.** One recorded run of 50 requests on one board; the round-trip times depend on WiFi
  conditions at that moment.
- **Baselines are simple.** Only round robin and nearest car are raced; FCFS and SCAN order the stops of one car
  and are not car-allocation rules (D12).

## 8. Conclusion

On the example building, allocating each call to the car with the least added total time (D3) gave a shorter
mean total time than round robin and nearest car in all 16 paired comparisons, with 95 % intervals that exclude
zero: from 4 % shorter (interfloor heavy, against round robin) to 45 % shorter (down_peak light, against
nearest). It also lowered wait, ride, the 95th
percentile and the maximum, and caused fewer refusals under overload. The same algorithm runs in C++ on an
ESP32-C6 over WiFi: on the real board it took all 50 decisions of a run, identical to the PC's, with a mean round
trip of 20.4 ms.
