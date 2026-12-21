# Parameters, request list and output format (To Do 6, 7, 10)

This document lists every simulation parameter (TD6, R13), the time-based request list and its generator (TD7,
R15, R16), and the simulator output (TD10, R21, R22). `R<n>`: [`requirements.md`](requirements.md); `D<n>`:
[`decisions.md`](decisions.md); `K§<n>`: [`contract/CONTRACT.md`](contract/CONTRACT.md).

## 1. The class contract (TD6)

The simulation parameters are defined by the **shared JSON contract agreed by the class** (R14), stored
unchanged in [`docs/contract/`](contract/): `CONTRACT.md` (explanation, in Hebrew),
`elevator-contract.schema.json` (JSON Schema draft 2020-12) and `example.config.json`. It is the work of the
course's student group and was circulated as the agreed format; this project uses it as is and does not modify
it (D5, D33).
The summary below is ours; the contract files are authoritative.

### 1.1 Conventions (K§2)

| Topic | Rule |
|---|---|
| Time | decimal seconds since simulation start (`t = 0`), not clock time (R33) |
| Floors | integers; negative = basement, 0 = ground (R34) |
| Speed, acceleration | floors/s, floors/s² (not metres) (R34) |
| Weight | kg |
| Keys | English `snake_case` (R35) |
| Extra keys | forbidden at every level: an undefined key makes the file invalid (R36) |

`Floors` has two forms (K§3, R37): an inclusive range `{"min": -2, "max": 20}`, or a non-empty list without
duplicates `[0, 10, 11, 12]` (a car that skips floors).

### 1.2 Configuration file (`SimulationConfig`, K§4-K§7)

| Path | Type | Required | Meaning |
|---|---|---|---|
| `seed` | integer | yes | seed of every random value of the run (R40) |
| `building.name` | string, non-empty | yes | building name |
| `building.address` | string | no | information only |
| `building.floors` | `Floors` | yes | all floors of the building |
| `building.metadata.building_type` | `office`, `residential`, `hotel`, `hospital`, `mixed` | no | hint on traffic |
| `building.metadata.lobby_floor` | integer | no | main entrance floor; must be a building floor |
| `building.metadata.occupants` | integer ≥ 0 | no | estimated occupants |
| `building.metadata.timezone` | string (IANA) | no | display only |
| `building.metadata.notes` | string | no | free text, never parsed |
| `building.elevators[]` | array, ≥ 1 | yes | the cars |
| `.id` | string, non-empty | yes | unique car ID, e.g. `"E1"` |
| `.floors` | `Floors` | yes | floors where the car stops; subset of the building floors |
| `.initial_floor` | integer | yes | floor at `t = 0`, not moving, doors closed (R45) |
| `.max_weight_kg` | number > 0 | yes | maximum passenger load |
| `.max_persons` | integer ≥ 1 | yes | maximum passengers |
| `.door_open_s` | number ≥ 0 | yes | from car stop to doors fully open (R46) |
| `.door_close_s` | number ≥ 0 | yes | from start of closing until the car can move (R46) |
| `.max_speed_floors_per_s` | number > 0 | yes | maximum speed |
| `.acceleration_floors_per_s2` | number > 0 | yes | acceleration; deceleration is equal (R44) |
| `.boarding_time_s.mean` | number > 0 | yes | mean boarding time of **one** passenger, also used for exit (R47) |
| `.boarding_time_s.std` | number ≥ 0 | yes | standard deviation (0 = always the mean) |
| `.boarding_time_s.min` | number ≥ 0 | yes | lower bound of the draw, `min ≤ mean` |

The contract also defines the messages exchanged with the algorithm (`Request`, `Response`, `ElevatorState`,
K§8-K§10). They are used unchanged on the ESP32 link (D11, design §7.2).

### 1.3 Our interpretation choices on contract parameters

| Topic | Rule | Decision |
|---|---|---|
| Passenger weight | not in the contract: constant **75 kg**. Effective capacity = `min(max_persons, floor(max_weight_kg / 75))`; `load_kg = 75 × persons`. Example: E1 1000 kg → 13 persons (limit 13); E2 1600 kg → 21 (limit 20). A car unable to carry one person is rejected | D18 |
| Boarding draw | one standard normal `z` per passenger, in file order; boarding time in car `e` = `max(min, mean + std × z)`, rounded to ms, reused for exit and after a retry | D20 |
| Seed | same configuration, same seed, same requests file → identical run in **our** simulator. Identical runs across other groups' simulators are not guaranteed (no shared random generator); exchanging `requests.csv` is the practical way to compare | D20 |
| Rounding | every decimal input is rounded once to 1 ms (`floor(x × 1000 + 0.5)`); speed or acceleration below 0.001 is rejected | D16 |
| Implementation limits | building span ≤ 200 floors, at most 16 cars (ESP32 memory) | design §2.1 (C9) |

## 2. Generator settings: `traffic.json` (TD7, D5, D19)

The contract has no traffic parameters and forbids extra keys (R36), so the generator reads an **optional,
separate** file. Without it, the simulation JSON alone is enough (R16).

```json
{ "profile": "up_peak", "duration_s": 600, "num_requests": 50 }
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `profile` | `up_peak`, `down_peak`, `lunch`, `interfloor` | `up_peak` | traffic pattern |
| `duration_s` | number > 0 | 600 | requests are spread over `[0, duration_s]` |
| `num_requests` | integer, 1..100000 | 50 | number of requests `N` |

All keys are optional; any other key is an error (design §5.2). Defaults: design §2.13 (C8).

Trip shares (from lobby / to lobby / other floors):

| Profile | From lobby | To lobby | Other |
|---|---|---|---|
| `up_peak` | 90 % | 0 % | 10 % |
| `down_peak` | 0 % | 90 % | 10 % |
| `lunch` | 45 % | 45 % | 10 % |
| `interfloor` | 0 % | 0 % | 100 % |

Algorithm (design §2.13): `N` uniform times in `[0, duration_s]`, sorted, rounded to ms, made strictly
increasing (+1 ms when equal); lobby = `lobby_floor`, else 0 if it is a floor, else the lowest floor; only trips
that at least one car can serve; IDs `R1..RN` in time order (so text and numeric order agree, R59). The random
stream is derived from the configuration `seed`.

Experiment files: `configs/traffic/<profile>_<load>.json`, with `light` = 40 and `heavy` = 150 requests in
600 s (design §5.6, C8).

Command:
```
python -m elevator generate --config configs/example.config.json [--traffic configs/traffic/up_peak_light.json] [--seed N] --out requests.csv
```

## 3. Request list: `requests.csv` (TD7, K§11)

One row = one passenger call (K§9). "target" in the statement is `dst` in the contract.

- UTF-8, separator `,`, decimal point `.` (R57).
- Header exactly `request_id,time_s,src,dst` (R58).
- Rows sorted by `time_s`, then by `request_id` (R59). Our files write times with 3 decimals (D24).

```csv
request_id,time_s,src,dst
R1,3.100,0,7
R2,9.850,0,12
```

Reading rules (design §5.2): unique non-empty IDs, IDs ending in `-retry<n>` are reserved (D8), `time_s` finite
and ≥ 0, integer floors, `src ≠ dst` and at least one car serving both (R69), non-decreasing time. Rows with equal
times are accepted in any order and processed in file order (D24).

## 4. Simulator output: `output.csv` (TD10, K§12)

Same columns as the request list plus the allocation (R21): header exactly
`request_id,time_s,src,dst,elevator_id,event,floor` (R60).

| `event` | `time_s` | `floor` | Meaning |
|---|---|---|---|
| `ASSIGN` | request time | `src` | the algorithm chose a car |
| `PICKUP` | doors fully open at `src` (or request time if the passenger joins while doors are open, D21) | `src` | the passenger boards |
| `DROPOFF` | doors fully open at `dst` | `dst` | the passenger leaves |

- One row per passenger per event, three rows per request, no lists in cells (R61, R62).
- Rows sorted by time, then by order of occurrence; times with 3 decimals (D24).

**How a stop is identified (TD10 "a line for each stop", R22, D24).** All `PICKUP`/`DROPOFF` rows sharing the
same `elevator_id`, `floor` and `time_s` describe **one stop** of that car. A stop where three passengers
leave and one boards is four rows with the same `(elevator_id, floor, time_s)`. The metric `stops` counts these
distinct triples (design §2.14).

Example (contract example configuration, cost method, `std = 0`; design §2.15):

```csv
request_id,time_s,src,dst,elevator_id,event,floor
R1,3.100,0,7,E1,ASSIGN,0
R1,5.100,0,7,E1,PICKUP,0
R2,9.850,0,12,E2,ASSIGN,0
R1,22.217,0,7,E1,DROPOFF,7
R2,22.983,0,12,E2,PICKUP,0
R2,40.983,0,12,E2,DROPOFF,12
```

Rows grouped into stops, taken from the recorded run `results/board_test/pc/output.csv` (example building, cost
method, 50 requests; `ASSIGN` rows left out, they are not stops):

| Stop `(elevator_id, floor, time_s)` | Rows of `output.csv` | What happens |
|---|---|---|
| `(E1, 0, 33.956)` | `R2,33.956,0,2,E1,PICKUP,0` and `R3,33.956,0,2,E1,PICKUP,0` | one stop, two passengers board |
| `(E1, 0, 38.510)` | `R4,38.510,0,7,E1,PICKUP,0` | one stop, one passenger boards |
| `(E1, 2, 49.508)` | `R2,49.508,0,2,E1,DROPOFF,2` and `R3,49.508,0,2,E1,DROPOFF,2` | one stop, two passengers leave |
| `(E1, 0, 82.579)` | `R5`, `R6`, `R7` `PICKUP` rows at `82.579`, floor 0 | one stop, three passengers board |
| `(E2, 0, 90.173)` | `R8,90.173,0,13,E2,PICKUP,0` | one stop of the other car |

Over the whole file, the 100 `PICKUP`/`DROPOFF` rows form 72 distinct triples, the value `stops` = 72 in
`results/board_test/pc/metrics.json`.

Metrics (K§12, R63): wait = `PICKUP − ASSIGN`, ride = `DROPOFF − PICKUP`, **total = `DROPOFF − ASSIGN`**.

### 4.1 Full car and retry IDs (D8)

If the assigned car arrives full, the contract requires a new request with a new ID (R54):
- When the full car **departs**, the simulator sends `<id>-retry1` (then `<id>-retry2`, ...; the counter is per
  passenger, never nested: `R5-retry2`, not `R5-retry1-retry1`). Same `src` and `dst`.
- The abandoned ID keeps its single `ASSIGN` row; this is the only exception to "three rows per request".
- Passenger total time = last `DROPOFF` − **first** `ASSIGN` (the original call, R4). Rows are grouped by base ID
  (the ID without `-retry<n>`) for metrics, and the number of retries is reported.

With the capacity filter (D17), retries can only occur when every possible car is saturated.

A saturated building never stops the run (D8 refinement, validated 21/12/2026): refusals are counted, however
many there are. Only more than 10 000 refusals of one passenger raise an error, as a guard against simulator bugs
(`RETRY_BUG_GUARD`, design §2.11).

### 4.2 Run metrics: `metrics.json`

`run` writes `metrics.json` next to `output.csv`; every value is computed from the output rows only
(design §2.14), so it works on any contract-format output.

| Key | Meaning |
|---|---|
| `method`, `seed`, `passengers` | run identification; passengers = base IDs |
| `mean_total_s`, `mean_wait_s`, `mean_ride_s` | means of total (first `ASSIGN` → last `DROPOFF`), wait and ride (R4, R63) |
| `p95_total_s`, `max_total_s` | 95th percentile (nearest rank) and maximum of total time |
| `stops` | distinct `(elevator_id, floor, time_s)` among `PICKUP`/`DROPOFF` rows (§4) |
| `retries` | number of retry IDs, i.e. refusals by a full car (D8) |
| `max_retries_per_passenger` | largest number of refusals suffered by one passenger |
| `passengers_with_retries` | passengers refused at least once |
| `state_messages` | `ElevatorState` messages sent to the allocator (D15) |
| `allocator_stats` | `queue_mismatches`, `persons_mismatches` (D15); with `--esp` also `mode`, `answers`, `mismatches`, `rtt_ms_mean`, `rtt_ms_max`, `fallback_reason` (D10) |

`compare` reports the same keys per run in `results/compare.csv` and their means per cell in
`results/summary.json` and `results/summary.md`.

## 5. Validation (D25)

| Input | Checks | Reaction |
|---|---|---|
| `config.json` | every schema rule (types, required keys, no extra key, minimums, enums), plus the 8 contract rules the schema cannot check (K§13, R64-R71): unique car IDs, car floors ⊆ building floors, `initial_floor` among the car's floors, range `max ≥ min`, boarding `min ≤ mean`, `lobby_floor` is a floor; plus D16, D18 and the limits above | whole file rejected before the run, every error listed with its path; exit code 2 |
| `traffic.json` | known keys only, valid profile, `duration_s > 0`, `num_requests` in 1..100000 | same |
| `requests.csv` | rules of §3, including `src ≠ dst` and a car serving both (K§13.6) | same, with row numbers |
| Message to the ESP (or fake ESP) | contract message rules | HTTP 400 (409 if not configured) |
| ESP answer | a valid `Response` for this request, car serving `src` and `dst` (K§13.8) | logged, then PC fallback (D10) |
| GUI request form | `src ≠ dst`, servable trip | refused with a message; the run continues |

Number rules in both languages: `true`/`false` are never numbers, `NaN` and text in numeric fields are errors,
and an integer field accepts a JSON number only if its fraction is zero (design §5.2).
