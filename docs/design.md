# Design: smart elevator system (To Do 3 and 4)

This document is the high-level design (TD3, R8, R9) and the low-level design (TD4, R10, R11) of the project.
It follows the validated decisions D1-D33 of `docs/decisions.md` and its annexes A (stop order), B (stop timeline)
and C (cost). `R<n>` refers to `docs/requirements.md`, `K§<n>` to `docs/contract/CONTRACT.md`.
A coder must be able to implement every task of section 12 from this document alone.

**As built (21/12/2026).** Tasks T1-T21 are implemented. This document was synchronized with the code where the
implementation added or changed something: C++ flags `-fno-exceptions -fno-rtti` (§3), firmware FQBN
`esp32:esp32:esp32c6:CDCOnBoot=cdc` with vendored ArduinoJson (§3, §9), `core/phase.py` (§3, §5.4), refusal
metrics and `RETRY_BUG_GUARD` (D8 refinement, §2.11, §2.14), GUI restart panel (`ScenarioCatalog`,
`GET /api/options`, `POST /api/reset`, §4.4, §5.8, §7.3), constructor options of `EspAllocator` and
`FakeEspServer` (§5.7), and the board tests of §12 T21: `BoardDriver` (§4.4, §5.7) with
`tests/link/test_board_replay.py`, skipped unless `ESP_ADDR` is set (run against the fake ESP), plus the scripted
real-board run recorded in `results/board_test/`.

Conventions used everywhere below:
- **Time is an integer number of milliseconds** (`*_ms`, 64-bit) inside every program (D16). Seconds appear only
  on the wire (JSON `time_s`, CSV `time_s`). `to_ms(x) = floor(x * 1000 + 0.5)`; `format_ms(ms)` = `"<ms//1000>.<ms%1000 as 3 digits>"`.
- "Config order" = order of `building.elevators` in the configuration file; it breaks every tie (D16, D22).
- `sign(x)` is +1, -1 or 0. A passenger "travels" in direction `sign(dst - src)`.
- Section 2 refines the annexes where they leave freedom. Each refinement is marked **[C1]...[C9]** and listed
  again in section 13 so that it can be validated.

---

## 1. High-level design (TD3)

### 1.1 Components

| # | Component | Where it runs | Responsibility | Decisions |
|---|---|---|---|---|
| C1 | **Files and validation** (`elevator/files/`) | PC | Strict reading and writing of `config.json`, `traffic.json`, `requests.csv`, `output.csv`, `messages.jsonl`; schema and K§13 checks; lists every error | R36-R43, R57-R71, D5, D24, D25 |
| C2 | **Request generator** (`elevator/gen/`) | PC | Builds `requests.csv` from the configuration and optional traffic settings | R15, R16, D19 |
| C3 | **Allocation core, Python** (`elevator/core/`) | PC | The algorithm: motion tables, stop planner (annex A), timeline estimator (annex B), car and fleet models, cost (annex C), capacity filter (D17), the three allocators behind `Allocator` | R2-R4, R12, R28, R52, R56, D3, D7, D10, D15-D18, D22 |
| C4 | **Simulator** (`elevator/sim/`) | PC | Event-driven building: physical cars, doors, boarding draws, retries, output rows, state messages to the allocator | R17, R18, R44-R48, R54, D8, D20, D21, D23 |
| C5 | **Metrics and experiments** (`elevator/sim/metrics.py`, `elevator/experiments/`) | PC | Metrics from `output.csv`; 3 methods x 4 profiles x 2 loads x 20 seeds; paired differences | R18, R63, D12 |
| C6 | **Remote allocation client** (`elevator/remote/esp_allocator.py`) | PC | `Allocator` that asks the ESP over HTTP, runs the PC copy in parallel, compares, falls back to the PC | R23-R25, D10, D11 |
| C7 | **GUI server** (`elevator/gui/`) + **web front end** (`web/`) | PC, browser on `127.0.0.1` | Live run in a background thread; JSON API; animated building, request form, decision costs, ESP/PC banner, result chart | R19, R29-R31, D9, D13, D27 |
| C8 | **Shared C++ allocation library** (`cpp/ElevatorCore/`) | PC (clang++) and ESP32 | Same algorithm as C3, plus JSON codec (ArduinoJson), ESP controller (idempotency, counters) and HTTP router | R23, D1, D16, D28 |
| C9 | **`alloc_cli`** (`cpp/tools/alloc_cli.cpp`) | PC | Executable around C8 speaking JSON lines on stdin/stdout | D29, D30 |
| C10 | **Fake ESP** (`elevator/remote/fake_esp.py`) | PC | HTTP server with the ESP's API, forwarding every HTTP request to `alloc_cli`; can delay or stop answering | D29 |
| C11 | **Firmware** (`firmware/elevator_esp32/`) | ESP32 | WiFi access point + web server; passes every HTTP request to the C8 router | R23-R25, D2, D11, D28, D33 |
| C12 | **CLI** (`elevator/cli.py`) | PC | `python -m elevator generate | run | compare | serve | fake-esp` | D32 |
| C13 | **Equivalence tools** (`elevator/remote/replay.py`) | PC (tests) | Replays a recorded message sequence on Python and `alloc_cli` and reports the first difference. On the board, equivalence is checked live by C6 (parallel PC copy, `mismatches`) | D1, D30 |

### 1.2 Component and data-flow diagram

```mermaid
flowchart LR
  subgraph Files["Files (configs/, results/)"]
    CFG[config.json<br/>contract, unchanged]
    TRF[traffic.json<br/>optional, D19]
    REQ[requests.csv]
    OUT[output.csv]
    LOG[messages.jsonl]
    SUM[summary.json / compare.csv]
  end

  subgraph PC["PC: Python 3.11+, standard library only"]
    VAL[C1 Files and validation]
    GEN[C2 RequestGenerator]
    ENG[C4 SimulationEngine<br/>SimCar, EventQueue]
    subgraph ALLOC["Allocator interface: configure / on_state / choose / commit"]
      LOC[C3 CostAllocator / RoundRobinAllocator / NearestAllocator<br/>FleetModel, CarModel, StopPlanner,<br/>TimelineEstimator, MotionTable]
      ESPA[C6 EspAllocator<br/>local copy + HttpEspLink]
      RECA[RecordingAllocator]
    end
    MET[C5 MetricsCalculator / ExperimentRunner]
    GUI[C7 GuiServer + LiveSession]
    FAKE[C10 FakeEspServer]
    REP[C13 SequenceReplayer]
  end

  subgraph CPP["C++17 shared library C8 (no Arduino code in the algorithm)"]
    CORE[ElevatorCore: same classes as C3<br/>+ JsonCodec + Controller + HttpRouter]
  end
  CLI9[C9 alloc_cli<br/>JSON lines]
  FW[C11 firmware on ESP32<br/>WiFi AP, WebServer]
  BR[Browser: web/index.html, app.js]

  CFG --> VAL
  TRF --> VAL
  VAL --> GEN --> REQ
  REQ --> VAL --> ENG
  ENG -- "Request, ElevatorState" --> ALLOC
  ALLOC -- "Decision (elevator_id, costs, queues)" --> ENG
  ENG --> OUT --> MET --> SUM
  RECA --> LOG --> REP
  ESPA -- "HTTP POST /config /request /state" --> FW
  ESPA -- "same HTTP, tests and demo backup" --> FAKE
  FAKE -- "stdin/stdout JSON lines" --> CLI9
  REP -- "JSON lines" --> CLI9
  CORE --- CLI9
  CORE --- FW
  GUI --> ENG
  BR -- "GET /api/state, POST /api/request" --> GUI
  SUM --> GUI
```

### 1.3 Deployment

```mermaid
flowchart TB
  subgraph Laptop["Laptop (macOS), no Internet needed"]
    B[Browser] -- "HTTP 127.0.0.1:8000" --> S["python -m elevator serve<br/>(GuiServer, LiveSession, SimulationEngine, EspAllocator)"]
    S -. "HTTP 127.0.0.1:8080 (backup)" .-> F["python -m elevator fake-esp"]
    F -- "pipe" --> A["build/alloc_cli (C++)"]
  end
  subgraph Board["ESP32-C6 (Waveshare ESP32-C6-Zero, D28)"]
    W["firmware: softAP 192.168.4.1, WebServer :80<br/>HttpRouter -> Controller -> FleetAllocator"]
  end
  S -- "WiFi, ESP's own access point (D11), HTTP :80" --> W
```

### 1.4 Interfaces between components

| Interface | From -> to | Data | Defined in |
|---|---|---|---|
| Files | user / generator -> simulator | `config.json` (contract), `traffic.json`, `requests.csv` | K§4-K§11, D19, §7.4 |
| `Allocator` (Python) | `SimulationEngine` -> allocators | `configure(BuildingConfig)`, `on_state(ElevatorState)`, `choose(Request) -> Decision`, `commit(Request, str)`, `stats()` | §5.4 |
| ESP HTTP API | `EspAllocator` -> firmware or fake ESP | contract objects exactly (no envelope): `POST /config`, `POST /request`, `POST /state`, `GET /status` | D11, §7.2 |
| `alloc_cli` protocol | Python -> C++ | one JSON object per line, one reply per line | §7.1 |
| GUI API | browser -> `GuiServer` | JSON over HTTP on `127.0.0.1` | §7.3 |
| Output | simulator -> analysis / GUI | `output.csv` (K§12, D24), `metrics.json`, `messages.jsonl` | §7.4 |

The browser never talks to the ESP (D27). The algorithm never reads a real clock: it uses only `time_s` from
messages (D10, D23). Real time is read only by `LiveSession` (playback speed) and `HttpEspLink` (round-trip time).

---

## 2. Exact algorithm specification (shared by Python and C++)

Everything in this section is implemented twice (C3 in Python, C8 in C++) except 2.9-2.13 (Python only).
Both implementations must give **identical integers** (D1, D16).

### 2.1 Units, rounding, constants
- Inputs rounded once at load time with `to_ms`: `door_open_s`, `door_close_s`, `boarding_time_s.mean/std/min`,
  `max_speed_floors_per_s` (-> `speed_milli`), `acceleration_floors_per_s2` (-> `accel_milli`), every `time_s`.
- Rejected at load: `speed_milli < 1` or `accel_milli < 1` (D16); effective capacity < 1 (D18).
- `PASSENGER_KG = 75`; `capacity = min(max_persons, floor(max_weight_kg / 75))` (D18); `load_kg = 75 * persons`.
- The algorithm uses only `board_ms = boarding mean in ms` (D20).
- Implementation limits (checked by validation in both languages, clear message): building span
  `max_floor - min_floor <= 200`, at most 16 elevators. **[C9]**

### 2.2 Motion table (annex A formulas)
Per car, for `k = 0..span` (span = highest minus lowest floor of that car), computed once:
```
v = speed_milli / 1000.0 ; a = accel_milli / 1000.0 ; vv_a = (v * v) / a      # IEEE double, this exact order
k = 0           : T = 0, B = 0
k < vv_a        : r = sqrt(k / a) ; T = 2.0 * r ; B = r
otherwise       : T = k / v + v / a ; B = k / v
travel_ms[k] = to_ms(T) ; brake_ms[k] = to_ms(B)
```
C++ is compiled with `-ffp-contract=off` (PC and ESP32). Check values: E1 of the example (0.8, 0.3):
`travel_ms[7] = 11417`, `travel_ms[12] = 17667`; E2 (1.2, 0.4): `travel_ms[10] = 11333`, `travel_ms[12] = 13000`.

### 2.3 Motion state and anchor (annex A "finding p and d")
`MotionState` is either `stopped(floor)` or `moving(floor = s, t0_ms, target)`. The anchor is `(p, d, stopped)`.
`AnchorResolver.resolve(state, now, table, car_floors, reference_queue, newcomer)`:

1. **Moving**, `K = |target - s|`, `e = now - t0`:
   - if `e >= travel_ms[K]`: the car has physically arrived; resolve as **stopped at `target`** (rule 2). **[C2]**
   - else if `e > brake_ms[K]`: braking has begun: `p = target`, `d = sign(target - s)`, `stopped = true` (forced stop). **[C2]**
   - else: `d = sign(target - s)`; `p = s + d*k` for the smallest `k` in `1..K` such that floor `s + d*k` is served
     by the car **and** `e <= brake_ms[k]` (exists: `k = K` qualifies); `stopped = false`.
2. **Stopped at `f`** (idle, doors opening, open or closing): `p = f`, `stopped = true`, and `d` =
   sign of (first floor of `reference_queue` different from `f`) `- f`; if none, `sign(newcomer.src - f)` when
   `newcomer.src != f`, else `sign(newcomer.dst - f)`; if there is no newcomer either, `d = +1`. **[C4]**

`reference_queue` is always the queue of the **last plan held by the caller before the change being applied**.

### 2.4 Stop planner (annex A "building the queue")
Input: anchor, riders (`pid`, `dst`, `seq`), waiting passengers (`pid`, `src`, `dst`, `seq`); `seq` = global
assignment order. Output: `Plan` = ordered list of `PlannedStop(floor, exits, boards)`; `queue = [s.floor ...]`.
```
x = anchor.p
for i, dir in enumerate([d, -d, d]):
    F = {}
    for r in riders:  if i > 0 or (r.dst - x) * dir >= 0:            F += {r.dst}
    for w in waiting:
        if sign(w.dst - w.src) == dir and (i > 0 or (w.src - x) * dir >= 0): F += {w.src, w.dst}
        if i == 0 and anchor.stopped and w.src == anchor.p:          F += {w.src}       # [C1]
    for f in F sorted ascending if dir > 0 else descending:
        exits  = riders with dst == f   (seq order)  -> removed from riders
        boards = waiting with src == f  (seq order)  -> removed from waiting, added to riders (kept in seq order)
        append PlannedStop(f, exits, boards)
if riders or waiting remain: PlanningError (cannot happen; proof in annex A text + [C1])
```
Pass 1 alone filters by position; passes 2 and 3 take all remaining riders and all remaining waiting
passengers travelling in their direction. The four cases of annex A's table are unit tests (T7).
**[C1]** When the car is stopped (or forced to stop) at `p`, everybody waiting at `p` boards at `p` in pass 1,
whatever their direction: this is D7 ("at a stop, everyone waiting there boards"), D21 (reopen) and annex C.

### 2.5 Algorithm car model (`CarModel`) and its phases
The model is what the algorithm believes (R52). Phases and fields:

| Phase | Meaning | Fields used |
|---|---|---|
| `IDLE` | doors closed at `floor`, nothing to do | `floor`, `t0_ms` (since) |
| `OPENING` | doors opening at `floor`, fully open at `t_open_ms` | `floor`, `t_open_ms` |
| `AT_FLOOR` | doors opened at `t_open_ms`; exchange ends at `exchange_end_ms`, then closing | `floor`, `t_open_ms`, `exchange_end_ms` |
| `MOVING` | left `floor` at `t0_ms` toward `target` | `floor`, `t0_ms`, `target` |

`motion_state()` = `moving(floor, t0_ms, target)` in `MOVING`, otherwise `stopped(floor)`.
`replan(now, newcomer)` = `StopPlanner.plan(AnchorResolver.resolve(motion_state(), now, ..., plan.queue, newcomer), riders, waiting)`
and stores the result as `plan`. Initial state (R45): `IDLE` at `initial_floor`, `t0_ms = 0`, empty lists.

**`assign(request)`** (`now = request.time_ms`, passenger `n` with next `seq`):
1. If `AT_FLOOR`, `n.src == floor`, `now < exchange_end_ms` and `len(riders) < capacity`: `n` boards now
   (added to riders), `exchange_end_ms += board_ms`; `replan(now, n)`; stop.
2. Otherwise add `n` to waiting; `replan(now, n)`; then:
   - `IDLE`: if plan is not empty: first stop `== floor` -> `OPENING`, `t_open_ms = now + door_open_ms`;
     else -> `MOVING(floor, t0 = now, target = first stop)` (annex B "idle car"). **[C3]**
   - `AT_FLOOR` and first stop `== floor` and `len(riders) < capacity` -> `OPENING`, `t_open_ms = now + door_open_ms` (reopen, D21). **[C3]**
   - `MOVING` and first stop `!= target` -> `target = first stop` (always reachable, see 2.3).
   - otherwise unchanged.

**`apply_state(state)`** (`t = state.time_ms`, `f = state.floor`, `q = state.queue`). An exact duplicate of the last
state of this car is ignored. Then:
- **Doors fully open** (`q` not empty and `q[0] == f`): exits = riders with `dst == f` (removed, delivered);
  boards = waiting with `src == f` in seq order while `len(riders) < capacity` (moved to riders); the other waiting
  with `src == f` are **forgotten** (refused, a retry will come). Phase `AT_FLOOR`, `t_open_ms = t`,
  `exchange_end_ms = t + (len(exits) + len(boards)) * board_ms`. `replan(t, None)`. If `plan.queue != q[1:]`:
  `queue_mismatches += 1`.
- **Departure** (`q` not empty, `q[0] != f`): waiting with `src == f` board in seq order while
  `len(riders) < capacity`, the rest are forgotten **[C5]**. Phase `MOVING(f, t0 = t, target = q[0])`.
  `replan(t, None)`; if `plan.queue != q`: `queue_mismatches += 1`. If `persons` present and `!= len(riders)`:
  `persons_mismatches += 1` (counted only, never corrected).
- **Closed, nothing to do** (`q` empty): same boarding/forgetting rule at `f`; phase `IDLE`, `t0_ms = t`;
  `replan(t, None)`; if the plan is not empty: `queue_mismatches += 1`.

### 2.6 Timeline estimator (annexes B and C)
`TimelineEstimator.estimate(car, plan, now) -> Timeline` with `dropoff_ms[pid]`, `pickup_ms[pid]`,
`stop_open_ms[]`, `capacity_ok`. Uses `door_open_ms`, `door_close_ms`, `board_ms`, `capacity`, `travel_ms`.
```
load = len(car.riders) ; capacity_ok = load <= capacity ; stops = plan.stops
if stops empty: return
start (gives D = doors-open time of stops[0], or a departure time dep from floor pos):
  IDLE at f     : if stops[0].floor == f: D = now + door_open_ms         else: dep = now, pos = f
  OPENING at f  : if stops[0].floor == f: D = max(t_open_ms, now)        else: dep = max(t_open_ms + door_close_ms, now), pos = f
  AT_FLOOR at f : if stops[0].floor == f: D = max(now, exchange_end_ms) + door_open_ms
                  else: dep = max(exchange_end_ms + door_close_ms, now), pos = f      # "uses now" rule, annex B
  MOVING s->tgt : q = stops[0].floor ; D = max(t0_ms + travel_ms[|q - s|] + door_open_ms, now)
for each stop i (when the start gave dep instead of D: D = dep + travel_ms[|stop.floor - pos|] + door_open_ms):
  dropoff_ms[p] = D for p in exits ; pickup_ms[p] = D for p in boards ; stop_open_ms += D
  load += len(boards) - len(exits) ; if load > capacity: capacity_ok = false
  dep = D + (len(exits) + len(boards)) * board_ms + door_close_ms ; pos = stop.floor
```
Riders who boarded "now" (rule 1 of `assign`) have no pickup entry; the caller records `pickup = now`.

### 2.7 Evaluation and cost (annex C, D17)
`CarModel.evaluate(request) -> CarEvaluation` is pure:
```
before = estimate(self, fresh plan at now with no newcomer, reference = self.plan.queue)
copy = deep copy of self ; copy.assign(request) ; after = estimate(copy, copy.plan, now)
arrival = after.dropoff_ms[request_id]
cost_ms = (arrival - now) + sum over pid in before.dropoff_ms of (after.dropoff_ms[pid] - before.dropoff_ms[pid])
capacity_ok = after.capacity_ok ; distance = |anchor(now).p - request.src| ; queue = copy.plan.queue
```
`FleetModel.evaluate` returns one `CarEvaluation` per car in config order; a car that does not serve both `src`
and `dst` gets `eligible = false` and null fields. Candidates = eligible and `capacity_ok`; if none, candidates =
eligible and `overflow = true` (D17). No eligible car -> `NoEligibleCarError`.

### 2.8 Selection rules (D3, D22)
- `CostAllocator`: minimum `(cost_ms, config index)`.
- `NearestAllocator`: minimum `(distance, config index)`.
- `RoundRobinAllocator`: `last` = config index of the last **committed** car, initially -1. Pick the first candidate
  with index > `last`, else the first candidate. `commit` sets `last` to the committed car (also when the ESP chose it).

### 2.9 Simulator car (`SimCar`, Python only)
Phases `IDLE`, `MOVING`, `OPENING`, `OPEN` (exchange running until `exchange_end_ms`), `CLOSING`. Exactly one
pending car event in every phase except `IDLE`; each (re)schedule increments `epoch`, and events carrying an old
epoch are ignored. Passengers are split into `riders`, `waiting` (planned) and `refused` (never planned).
The car replans with the **same** `AnchorResolver` and `StopPlanner` after every change of its passenger sets and
at every departure, using its own previous queue as reference. Boarding time of passenger `p` in this car =
`p.boarding_ms` (2.12).

| Trigger | Action | Effects |
|---|---|---|
| `assign(p, now)`, phase `OPEN`, `p.src == floor` | full: `refused`; else rider now, PICKUP at `now` (D21), `exchange_end += p.boarding_ms`, reschedule `CLOSE_START` | PICKUP row |
| `assign`, phase `CLOSING`, `p.src == floor` | full: `refused` (no reopen, D21); else waiting, replan, phase `OPENING`, `DOORS_OPENED` at `now + door_open_ms` | - |
| `assign`, phase `IDLE` | waiting, replan; first stop `== floor`: `OPENING` (+door_open); else depart at `now` | departure: state message |
| `assign`, phase `MOVING` | waiting, replan; if first stop `!= target`: retarget, `ARRIVAL` at `t0 + travel_ms[|new - s|]` | - |
| `assign`, other cases | waiting, replan | - |
| `ARRIVAL` | phase `OPENING` at target, `DOORS_OPENED` at `t + door_open_ms` | - |
| `DOORS_OPENED` at `t` | riders with `dst == floor` leave (DROPOFF `t`); waiting with `src == floor` board in seq order up to capacity (PICKUP `t`); the others move to `refused`; `exchange_end = t + sum of their boarding_ms`; replan; phase `OPEN`; `CLOSE_START` at `exchange_end` | rows, then state `floor, [floor] + queue, persons, load_kg` |
| `CLOSE_START` | phase `CLOSING`, `CLOSED` at `t + door_close_ms` | - |
| `CLOSED` at `t` | every refused passenger: `RetryNeeded(p, t)` and removed; replan with `moving(floor, t, first)`; plan not empty: depart (phase `MOVING`, `ARRIVAL` at `t + travel_ms[k]`); else `IDLE` | state `floor, queue, persons, load_kg` (departure) or `floor, []` (idle) |
| `hold_door(now)` (D9) | phase `OPEN` only: `exchange_end += 5000`, reschedule `CLOSE_START`; otherwise refused with a message | - |

Invariant: `len(riders) <= capacity` at all times (raises `SimulationError` otherwise, R48).

### 2.10 Engine event order (D23)
Priority key `(time_ms, class, sub, seq)`: class 0 = car event (`sub` = config index of the car), class 1 = retry,
class 2 = new request (`sub` = file index, live requests after file ones), `seq` = insertion counter.
Handling a request (new, retry or live), in this order: `decision = allocator.choose(r)`; check that the chosen car
exists and serves `src` and `dst` (R71, else `SimulationError`); write `ASSIGN`; `allocator.commit(r, id)`;
`SimCar.assign`; process effects in emission order (rows, scheduled events, `StateReport -> allocator.on_state`,
`RetryNeeded -> retry event at its time`). The run ends when the queue is empty; undelivered passengers then raise
`SimulationError`.

### 2.11 Retries (D8)
A refused passenger gets a new request `<passenger_id>-retry<n>` (`n` = 1, 2, ... counted per passenger, never
nested), `time_s` = departure time, same `src`, `dst`, `z`. The old ID keeps its single `ASSIGN` row.
Input files may not use IDs matching `-retry\d+$` (validation error). A saturated building never stops the
run (D8 refinement, 21/12/2026): refusals are counted and reported (`retries`, `max_retries_per_passenger`,
`passengers_with_retries`). Only more than 10 000 retries for one passenger (`RETRY_BUG_GUARD`) raises
`SimulationError`, as a guard against simulator bugs.

### 2.12 Boarding draws (D20)
`BoardingSampler(seed)` uses `random.Random(f"boarding:{seed}")` and `normalvariate(0.0, 1.0)`: one `z` per
passenger in file order before the run, then one per live request as it is added. In car `c`:
`boarding_ms = max(min_ms, floor(mean_ms + std_ms * z + 0.5))`, fixed when the passenger is assigned to `c`,
used for entry and exit, recomputed for the new car after a retry with the same `z`.

### 2.13 Generator (D19)
```
rng = random.Random(f"requests:{seed}")
times = sorted(to_ms(rng.uniform(0.0, duration_s)) for _ in range(N)) ; for i >= 1: times[i] = max(times[i], times[i-1] + 1)
lobby = metadata.lobby_floor, else 0 if it is a building floor, else the lowest building floor
from_list  = sorted floors f != lobby with servable(lobby, f)
to_list    = sorted floors f != lobby with servable(f, lobby)
other_list = sorted pairs (s, d), s != d, s != lobby, d != lobby, servable(s, d)   (lexicographic)
for i in 0..N-1 (time order): u = rng.random()
    u < share_from            : (lobby, rng.choice(from_list))
    u < share_from + share_to : (rng.choice(to_list), lobby)
    else                      : rng.choice(other_list)
IDs R1..RN in time order.
```
Shares (from / to / other): `up_peak` 0.90/0/0.10, `down_peak` 0/0.90/0.10, `lunch` 0.45/0.45/0.10,
`interfloor` 0/0/1. A needed list that is empty -> `InvalidInputError`. Defaults when no `traffic.json`:
`up_peak`, 600 s, 50 requests **[C8]**. `servable(s, d)` = some car serves both.

### 2.14 Metrics and statistics (D12)
From output rows only (works on any contract file): group rows by base ID (ID without `-retry\d+`).
Per passenger: `total = last DROPOFF - first ASSIGN`, `wait = PICKUP of the final ID - first ASSIGN`,
`ride = DROPOFF - PICKUP` of the final ID. Run metrics: passengers, mean total, mean wait, mean ride, p95 total
(nearest rank: sorted values, index `ceil(0.95 n) - 1`), max total, stops (distinct `(elevator_id, floor, time_s)`
among PICKUP/DROPOFF rows), retries (IDs with the suffix), `max_retries_per_passenger` (largest retry count of one
passenger) and `passengers_with_retries` (passengers refused at least once) (D8 refinement). Paired comparison per (profile, load) and baseline:
`d_i = mean_total(baseline) - mean_total(cost)` per seed; report mean, sample std, 95 % interval
`mean ± t(n-1) * s / sqrt(n)` with a hard-coded two-sided 0.975 t table for df 1..30 (12.706, 4.303, 3.182, 2.776,
2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042) and 1.96 beyond.

### 2.15 Golden values (D30), computed with sections 2.2-2.9 and std = 0
Example configuration, requests `R1,3.10,0,7` and `R2,9.85,0,12`:
- R1: only E1 serves 7; cost 19117; `ASSIGN 3.100`, `PICKUP 5.100`, `DROPOFF 22.217` (annex B).
- R2: E1 cost 52851 (queue `[7, 0, 12]`), E2 cost 31133 (queue `[0, 12]`); cost method picks E2;
  `ASSIGN 9.850`, `PICKUP 22.983`, `DROPOFF 40.983`.

---

## 3. Repository and package layout (D26, D28, D32)

```
elevator/                      Python package, standard library only, Python >= 3.11
  __init__.py  __main__.py     __main__ calls cli.main()
  cli.py                       argparse: generate | run | compare | serve | fake-esp
  errors.py                    ElevatorError and subclasses, ValidationIssue
  timeutil.py                  to_ms(), format_ms(), seconds()
  domain/  config.py           FloorSet, BoardingSpec, ElevatorSpec, BuildingConfig
           messages.py         Request, Response, ElevatorState
  files/   strict_json.py      loads_strict()
           config_validator.py ConfigValidator, load_config()
           message_validator.py MessageValidator
           requests_csv.py     RequestsCsvReader, RequestsCsvWriter
           output_csv.py       OutputRow, OutputCsvWriter, OutputCsvReader
           traffic.py          TrafficSettings, load_traffic()
           message_log.py      MessageLog
  gen/     generator.py        RequestGenerator
  core/    motion.py           MotionTable                   <-> cpp motion.h/.cpp
           phase.py            ModelPhase (own module: imported by car_model and timeline; re-exported by car_model)
           planner.py          MotionState, Anchor, AnchorResolver, PlanPassenger, PlannedStop, Plan, StopPlanner
                                                             <-> stop_planner.h/.cpp
           timeline.py         Timeline, TimelineEstimator   <-> timeline.h/.cpp
           car_model.py        CarModel, CarEvaluation       <-> car_model.h/.cpp
           fleet.py            FleetModel                    <-> fleet_model.h/.cpp
           allocators.py       Decision, Allocator, FleetAllocator, CostAllocator, RoundRobinAllocator,
                               NearestAllocator, make_allocator() <-> allocators.h/.cpp
           recording.py        RecordingAllocator
  sim/     passenger.py        PassengerState, Passenger
           boarding.py         BoardingSampler
           events.py           EventKind, Event, EventQueue
           effects.py          ScheduleEvent, StateReport, PassengerEvent, RetryNeeded
           car.py              SimPhase, SimCar, CarView
           engine.py           SimulationEngine, EngineSnapshot, RunResult
           metrics.py          RunMetrics, MetricsCalculator
  experiments/ compare.py      ExperimentRunner, PairedComparison
  remote/  esp_link.py         HttpEspLink
           esp_allocator.py    EspAllocator
           cpp_process.py      CppBuilder, CppCoreProcess
           fake_esp.py         FakeEspServer
           replay.py           CoreDriver, PythonCoreDriver, CppCoreDriver, BoardDriver, SequenceReplayer
  gui/     session.py          LiveSession
           scenarios.py        Scenario, ScenarioCatalog
           snapshot.py         snapshot helpers (car, waiting, decision, row dicts), LiveMetrics
           server.py           GuiServer, ApiHandler
web/       index.html  app.js  style.css          plain files, no CDN, no build (D27)
cpp/       ElevatorCore/library.properties        Arduino library layout, depends=ArduinoJson
           ElevatorCore/src/  types.h motion.h/.cpp stop_planner.h/.cpp timeline.h/.cpp car_model.h/.cpp
                              fleet_model.h/.cpp allocators.h/.cpp controller.h/.cpp
                              json_codec.h/.cpp http_router.h/.cpp ElevatorCore.h (umbrella header)
           tools/alloc_cli.cpp
           third_party/ArduinoJson.h  third_party/ArduinoJson.LICENSE.txt   (vendored v7 single header, MIT)
firmware/  elevator_esp32/elevator_esp32.ino  secrets.example.h  (secrets.h ignored, D33)  README.md
tests/     __init__.py  sim_fixtures.py  unit/  integration/  equivalence/  link/   (each folder has __init__.py)
configs/   example.config.json (contract example, unchanged)  tiny_capacity.config.json
           (the skip-floor test building is built in code: tests/equivalence/cpp_support.py)
           traffic/{up_peak,down_peak,lunch,interfloor}_{light,heavy}.json
results/   generated outputs (output.csv, metrics.json, messages.jsonl, compare.csv, summary.json, summary.md);
           board_test/ = recorded real-board run (esp/ and pc/ output.csv + metrics.json)
build/     alloc_cli (ignored)
pyproject.toml                 project metadata only; no runtime dependency
```

Why the C++ lives in `cpp/ElevatorCore/` as an **Arduino library**: `arduino-cli compile --library cpp/ElevatorCore`
(or a symlink in the Arduino libraries folder) lets the firmware include it unchanged, and the PC compiles the
same `src/*.cpp` with clang++ into `build/alloc_cli`. The algorithm files contain no Arduino and no JSON code;
only `json_codec.cpp` includes ArduinoJson. No exceptions and no RTTI in C++ (errors are returned as values),
so the code builds with any ESP32 Arduino setting. PC build command (used by `CppBuilder`, also documented):
```
clang++ -std=c++17 -O2 -Wall -Wextra -ffp-contract=off -fno-exceptions -fno-rtti \
        -I cpp/ElevatorCore/src -I cpp/third_party \
        cpp/ElevatorCore/src/*.cpp cpp/tools/alloc_cli.cpp -o build/alloc_cli
```
`-fno-exceptions -fno-rtti` enforce the "no exceptions, no RTTI" rule at compile time (flags in
`elevator/remote/cpp_process.py`, `CXX_FLAGS`).
Firmware build, as used on the Waveshare ESP32-C6-Zero (details in `firmware/README.md`):
`arduino-cli compile --fqbn esp32:esp32:esp32c6:CDCOnBoot=cdc --library cpp/ElevatorCore --library cpp/third_party
--build-property compiler.cpp.extra_flags=-ffp-contract=off --warnings all firmware/elevator_esp32`.
`CDCOnBoot=cdc` sends `Serial` to the native USB-C port; `--library cpp/third_party` uses the vendored ArduinoJson
header, so no library manager is needed.

CLI (D32): `python -m elevator generate --config C [--traffic T] [--seed N] --out requests.csv`;
`run --config C --requests R [--method cost|round_robin|nearest] [--seed N] [--out results/output.csv] [--log results/messages.jsonl] [--esp ADDR]`;
`compare --config C [--traffic-dir configs/traffic] [--seeds 20] [--out results/]`;
`serve --config C [--requests R] [--method M] [--esp ADDR] [--port 8000]`;
`fake-esp [--port 8080] [--delay-ms N] [--stop-after N]` (fifth command, see [C7]).
Exit codes: 0 success, 2 invalid input (every `ValidationIssue` printed on stderr, one per line), 1 internal error.

---

## 4. Class diagrams (TD4)

### 4.1 Domain, files, generator

```mermaid
classDiagram
  class FloorSet {
    +floors: Tuple~int~
    +contains(floor: int) bool
    +min() int
    +max() int
    +span() int
  }
  class BoardingSpec {
    +mean_ms: int
    +std_ms: int
    +min_ms: int
  }
  class ElevatorSpec {
    +id: str
    +floors: FloorSet
    +initial_floor: int
    +capacity: int
    +door_open_ms: int
    +door_close_ms: int
    +speed_milli: int
    +accel_milli: int
    +boarding: BoardingSpec
    +serves(src: int, dst: int) bool
  }
  class BuildingConfig {
    +seed: int
    +name: str
    +floors: FloorSet
    +lobby_floor: int
    +elevators: Tuple~ElevatorSpec~
    +raw: dict
    +index_of(elevator_id: str) int
    +elevator(elevator_id: str) ElevatorSpec
    +servable(src: int, dst: int) bool
    +with_seed(seed: int) BuildingConfig
  }
  class Request {
    +request_id: str
    +time_ms: int
    +src: int
    +dst: int
    +from_wire(data: dict) Request
    +to_wire() dict
  }
  class Response {
    +request_id: str
    +elevator_id: str
    +from_wire(data: dict) Response
    +to_wire() dict
  }
  class ElevatorState {
    +elevator_id: str
    +time_ms: int
    +floor: int
    +queue: Tuple~int~
    +persons: Optional~int~
    +load_kg: Optional~float~
    +from_wire(data: dict) ElevatorState
    +to_wire() dict
  }
  class ConfigValidator {
    +validate(data: object) List~ValidationIssue~
    +build(data: dict) BuildingConfig
  }
  class MessageValidator {
    +request(data: object, config: BuildingConfig) List~ValidationIssue~
    +response(data: object, request: Request, config: BuildingConfig) List~ValidationIssue~
    +state(data: object, config: BuildingConfig) List~ValidationIssue~
  }
  class RequestsCsvReader {
    +read(path: Path, config: BuildingConfig) List~Request~
  }
  class RequestsCsvWriter {
    +write(path: Path, requests: Sequence~Request~) None
  }
  class OutputRow {
    +request_id: str
    +time_ms: int
    +src: int
    +dst: int
    +elevator_id: str
    +event: str
    +floor: int
  }
  class OutputCsvWriter {
    +write(path: Path, rows: Sequence~OutputRow~) None
  }
  class OutputCsvReader {
    +read(path: Path) List~OutputRow~
  }
  class TrafficSettings {
    +profile: str
    +duration_s: float
    +num_requests: int
    +shares() Tuple~float~
  }
  class MessageLog {
    +open_for_write(path: Path) MessageLog
    +write_config(method: str, raw_config: dict) None
    +write_state(state: ElevatorState) None
    +write_request(request: Request, committed: str, decision: Decision) None
    +read(path: Path) List~dict~
    +close() None
  }
  class RequestGenerator {
    +RequestGenerator(config: BuildingConfig, traffic: TrafficSettings)
    +generate() List~Request~
  }
  BuildingConfig *-- ElevatorSpec
  BuildingConfig *-- FloorSet
  ElevatorSpec *-- BoardingSpec
  ElevatorSpec *-- FloorSet
  ConfigValidator ..> BuildingConfig : builds
  RequestsCsvReader ..> MessageValidator
  RequestsCsvReader ..> Request
  RequestGenerator ..> BuildingConfig
  RequestGenerator ..> TrafficSettings
  RequestGenerator ..> Request
  OutputCsvWriter ..> OutputRow
```

### 4.2 Allocation core (identical class names in Python and C++)

```mermaid
classDiagram
  class MotionTable {
    +MotionTable(speed_milli: int, accel_milli: int, span: int)
    +travel_ms(k: int) int
    +brake_ms(k: int) int
    +to_wire() dict
  }
  class MotionState {
    +moving: bool
    +floor: int
    +t0_ms: int
    +target: int
    +stopped(floor: int) MotionState
    +moving_from(floor: int, t0_ms: int, target: int) MotionState
  }
  class Anchor {
    +floor: int
    +direction: int
    +stopped: bool
  }
  class AnchorResolver {
    +resolve(state: MotionState, now_ms: int, table: MotionTable, floors: FloorSet, reference_queue: Sequence~int~, newcomer: Optional~PlanPassenger~) Anchor
  }
  class PlanPassenger {
    +pid: str
    +src: int
    +dst: int
    +seq: int
  }
  class PlannedStop {
    +floor: int
    +exits: Tuple~str~
    +boards: Tuple~str~
  }
  class Plan {
    +stops: Tuple~PlannedStop~
    +queue() List~int~
  }
  class StopPlanner {
    +plan(anchor: Anchor, riders: Sequence~PlanPassenger~, waiting: Sequence~PlanPassenger~) Plan
  }
  class Timeline {
    +dropoff_ms: dict
    +pickup_ms: dict
    +stop_open_ms: Tuple~int~
    +capacity_ok: bool
  }
  class TimelineEstimator {
    +estimate(car: CarModel, plan: Plan, now_ms: int) Timeline
  }
  class ModelPhase {
    <<enumeration>>
    IDLE
    OPENING
    AT_FLOOR
    MOVING
  }
  class CarModel {
    +CarModel(spec: ElevatorSpec, table: MotionTable)
    +elevator_id: str
    +phase: ModelPhase
    +plan: Plan
    +motion_state() MotionState
    +first_reachable_floor(now_ms: int) int
    +evaluate(request: Request, seq: int) CarEvaluation
    +assign(request: Request, seq: int) None
    +apply_state(state: ElevatorState) None
    +copy() CarModel
    +snapshot() dict
  }
  class CarEvaluation {
    +elevator_id: str
    +eligible: bool
    +capacity_ok: bool
    +cost_ms: Optional~int~
    +distance: Optional~int~
    +arrival_ms: Optional~int~
    +queue: Tuple~int~
    +to_wire() dict
  }
  class FleetModel {
    +FleetModel(config: BuildingConfig)
    +cars: Tuple~CarModel~
    +car(elevator_id: str) CarModel
    +evaluate(request: Request) Tuple~CarEvaluation~
    +candidates(evaluations: Sequence~CarEvaluation~) Tuple
    +assign(request: Request, elevator_id: str) None
    +apply_state(state: ElevatorState) None
    +snapshot() List~dict~
    +tables() List~dict~
    +stats() dict
  }
  class Decision {
    +request_id: str
    +elevator_id: str
    +overflow: bool
    +evaluations: Tuple~CarEvaluation~
    +source: str
    +local_elevator_id: Optional~str~
    +rtt_ms: Optional~float~
    +to_wire() dict
  }
  class Allocator {
    <<interface>>
    +name: str
    +configure(config: BuildingConfig) None
    +on_state(state: ElevatorState) None
    +choose(request: Request) Decision
    +commit(request: Request, elevator_id: str) None
    +stats() dict
  }
  class FleetAllocator {
    <<abstract>>
    +fleet: FleetModel
    #_pick(request: Request, candidates: Sequence~CarEvaluation~) CarEvaluation
    #_after_commit(elevator_id: str) None
  }
  class CostAllocator
  class RoundRobinAllocator {
    -_last_index: int
  }
  class NearestAllocator
  class RecordingAllocator {
    +RecordingAllocator(inner: Allocator, log: MessageLog)
  }
  Allocator <|.. FleetAllocator
  FleetAllocator <|-- CostAllocator
  FleetAllocator <|-- RoundRobinAllocator
  FleetAllocator <|-- NearestAllocator
  Allocator <|.. RecordingAllocator
  RecordingAllocator o-- Allocator : inner
  FleetAllocator *-- FleetModel
  FleetModel *-- CarModel
  CarModel *-- MotionTable
  CarModel *-- Plan
  CarModel ..> AnchorResolver
  CarModel ..> StopPlanner
  CarModel ..> TimelineEstimator
  CarModel ..> CarEvaluation
  Plan *-- PlannedStop
  StopPlanner ..> Anchor
  StopPlanner ..> PlanPassenger
  AnchorResolver ..> MotionState
  TimelineEstimator ..> Timeline
  Allocator ..> Decision
  Decision *-- CarEvaluation
```

### 4.3 Simulator and experiments

```mermaid
classDiagram
  class PassengerState {
    <<enumeration>>
    WAITING
    RIDING
    REFUSED
    DELIVERED
  }
  class Passenger {
    +passenger_id: str
    +request_id: str
    +src: int
    +dst: int
    +z: float
    +first_assign_ms: int
    +elevator_id: Optional~str~
    +seq: int
    +retries: int
    +boarding_ms: int
    +state: PassengerState
    +current_request(time_ms: int) Request
    +start_retry(time_ms: int) Request
    +to_plan() PlanPassenger
  }
  class BoardingSampler {
    +BoardingSampler(seed: int)
    +next_z() float
    +boarding_ms(spec: BoardingSpec, z: float) int
  }
  class EventKind {
    <<enumeration>>
    ARRIVAL
    DOORS_OPENED
    CLOSE_START
    CLOSED
    RETRY
    REQUEST
  }
  class Event {
    +time_ms: int
    +kind: EventKind
    +car_index: int
    +epoch: int
    +passenger: Optional~Passenger~
  }
  class EventQueue {
    +push(event: Event) None
    +pop() Event
    +peek_time() Optional~int~
    +__len__() int
  }
  class SimPhase {
    <<enumeration>>
    IDLE
    MOVING
    OPENING
    OPEN
    CLOSING
  }
  class SimCar {
    +SimCar(spec: ElevatorSpec, table: MotionTable, index: int)
    +phase: SimPhase
    +epoch: int
    +persons() int
    +queue() List~int~
    +assign(passenger: Passenger, now_ms: int) List~Effect~
    +handle(event: Event) List~Effect~
    +hold_door(now_ms: int) List~Effect~
    +view(now_ms: int) CarView
  }
  class CarView {
    +elevator_id: str
    +position: float
    +floor: int
    +direction: int
    +speed: float
    +phase: str
    +doors: str
    +persons: int
    +load_kg: float
    +capacity: int
    +queue: Tuple~int~
    +riders: Tuple~Passenger~
  }
  class ScheduleEvent {
    +kind: EventKind
    +time_ms: int
    +epoch: int
  }
  class StateReport {
    +state: ElevatorState
  }
  class PassengerEvent {
    +event: str
    +passenger: Passenger
    +time_ms: int
    +floor: int
  }
  class RetryNeeded {
    +passenger: Passenger
    +time_ms: int
  }
  class SimulationEngine {
    +SimulationEngine(config: BuildingConfig, allocator: Allocator)
    +now_ms: int
    +load_requests(requests: Sequence~Request~) None
    +add_request(request: Request) None
    +hold_door(elevator_id: str) str
    +run_until(time_ms: int) None
    +run_to_completion() RunResult
    +snapshot() EngineSnapshot
  }
  class EngineSnapshot {
    +now_ms: int
    +cars: Tuple~CarView~
    +waiting: Tuple~Passenger~
    +delivered: int
    +last_decision: Optional~Decision~
    +recent_rows: Tuple~OutputRow~
  }
  class RunResult {
    +rows: Tuple~OutputRow~
    +metrics: RunMetrics
    +allocator_stats: dict
    +state_messages: int
  }
  class RunMetrics {
    +passengers: int
    +mean_total_s: float
    +mean_wait_s: float
    +mean_ride_s: float
    +p95_total_s: float
    +max_total_s: float
    +stops: int
    +retries: int
    +max_retries_per_passenger: int
    +passengers_with_retries: int
    +to_dict() dict
  }
  class MetricsCalculator {
    +compute(rows: Sequence~OutputRow~) RunMetrics
  }
  class ExperimentRunner {
    +ExperimentRunner(config: BuildingConfig, traffic_files: Sequence~Path~, seeds: Sequence~int~, methods: Sequence~str~)
    +run() List~dict~
    +summarize(runs: Sequence~dict~) dict
    +write(out_dir: Path, runs: Sequence~dict~, summary: dict) None
  }
  class PairedComparison {
    +compute(baseline: Sequence~float~, method: Sequence~float~) dict
  }
  SimulationEngine *-- SimCar
  SimulationEngine *-- EventQueue
  SimulationEngine *-- BoardingSampler
  SimulationEngine o-- Allocator
  SimulationEngine *-- Passenger
  SimulationEngine ..> MetricsCalculator
  SimulationEngine ..> RunResult
  SimulationEngine ..> EngineSnapshot
  SimCar *-- MotionTable
  SimCar ..> AnchorResolver
  SimCar ..> StopPlanner
  SimCar ..> ScheduleEvent
  SimCar ..> StateReport
  SimCar ..> PassengerEvent
  SimCar ..> RetryNeeded
  SimCar ..> CarView
  EventQueue o-- Event
  ExperimentRunner ..> RequestGenerator
  ExperimentRunner ..> SimulationEngine
  ExperimentRunner ..> PairedComparison
  RunResult *-- RunMetrics
```
`Effect` is the type alias `ScheduleEvent | StateReport | PassengerEvent | RetryNeeded`.

### 4.4 Remote link, equivalence, GUI

```mermaid
classDiagram
  class HttpEspLink {
    +HttpEspLink(address: str, timeout_s: float, retries: int)
    +post_config(raw_config: dict, method: str) None
    +post_request(request: Request) Tuple
    +post_state(state: ElevatorState) None
    +get_status() dict
  }
  class EspAllocator {
    +EspAllocator(local: FleetAllocator, link: HttpEspLink, remote_method: Optional~str~, log: Optional~TextIO~)
    +mode: str
    +fallback_reason: Optional~str~
    +pending_request_id: Optional~str~
  }
  class CppBuilder {
    +CppBuilder(repo_root: Path, compiler: Optional~str~)
    +find_compiler() Optional~str~
    +ensure_built() Path
  }
  class CppCoreProcess {
    +CppCoreProcess(binary: Path)
    +start() None
    +call(command: dict) dict
    +http(method: str, path: str, query: str, body: str) Tuple
    +close() None
  }
  class FakeEspServer {
    +FakeEspServer(core: CppCoreProcess, host: str, port: int, delay_ms: int, stop_after: Optional~int~, verbose: bool)
    +address: Tuple
    +start_in_thread() Tuple
    +serve_forever() None
    +shutdown() None
  }
  class CoreDriver {
    <<interface>>
    +configure(method: str, raw_config: dict) None
    +state(state: dict) None
    +decide(request: dict, committed: str) dict
    +snapshot() Optional~List~
    +tables() Optional~List~
  }
  class PythonCoreDriver
  class CppCoreDriver {
    +CppCoreDriver(process: CppCoreProcess)
  }
  class BoardDriver {
    +BoardDriver(link: HttpEspLink)
    +round_trips_ms: List~float~
  }
  class SequenceReplayer {
    +SequenceReplayer(reference: CoreDriver, candidate: CoreDriver)
    +replay(lines: Sequence~dict~) ReplayReport
  }
  class LiveSession {
    +LiveSession(engine: SimulationEngine, allocator: Allocator, results_path: Path, catalog: Optional~ScenarioCatalog~, scenario: str)
    +from_catalog(catalog: ScenarioCatalog, method: str, scenario: str, results_path: Path) LiveSession
    +start() None
    +stop() None
    +latest_snapshot() dict
    +options() dict
    +submit(src: int, dst: int) str
    +control(action: str, speed: Optional~int~) None
    +hold_door(elevator_id: str) str
    +reset(method: str, scenario: str) None
    +results() Optional~dict~
  }
  class ScenarioCatalog {
    +ScenarioCatalog(config: BuildingConfig, requests_path: Optional~Path~, traffic_dir: Optional~Path~, allocator_factory: Callable)
    +default_name() str
    +scenarios() List~Scenario~
    +requests(name: str) List~Request~
    +build(method: str, name: str) Tuple
  }
  class GuiServer {
    +GuiServer(session: LiveSession, web_dir: Path, port: int)
    +serve_forever() None
    +shutdown() None
  }
  class ApiHandler {
    +do_GET() None
    +do_POST() None
  }
  Allocator <|.. EspAllocator
  EspAllocator *-- FleetAllocator : local
  EspAllocator *-- HttpEspLink
  FakeEspServer o-- CppCoreProcess
  CppBuilder ..> CppCoreProcess : builds binary for
  CoreDriver <|.. PythonCoreDriver
  CoreDriver <|.. CppCoreDriver
  CppCoreDriver o-- CppCoreProcess
  CoreDriver <|.. BoardDriver
  BoardDriver o-- HttpEspLink
  PythonCoreDriver *-- FleetAllocator
  SequenceReplayer o-- CoreDriver
  LiveSession *-- SimulationEngine
  LiveSession o-- ScenarioCatalog : restart
  ScenarioCatalog ..> SimulationEngine : builds
  GuiServer o-- LiveSession
  GuiServer ..> ApiHandler
```

### 4.5 C++ library (`cpp/ElevatorCore/src`)

```mermaid
classDiagram
  class CarSpec {
    +std::string id
    +std::vector~int~ floors
    +int initial_floor
    +int capacity
    +int64_t door_open_ms
    +int64_t door_close_ms
    +int64_t board_ms
    +int64_t speed_milli
    +int64_t accel_milli
    +bool serves(int floor) const
  }
  class FleetConfig {
    +std::vector~CarSpec~ cars
    +std::vector~int~ building_floors
    +int index_of(const std::string& id) const
  }
  class MotionTable {
    +MotionTable(int64_t speed_milli, int64_t accel_milli, int span)
    +int64_t travel_ms(int k) const
    +int64_t brake_ms(int k) const
  }
  class AnchorResolver {
    +static Anchor resolve(const MotionState&, int64_t now_ms, const MotionTable&, const CarSpec&, const std::vector~int~& reference_queue, const PlanPassenger* newcomer)
  }
  class StopPlanner {
    +static bool plan(const Anchor&, std::vector~PlanPassenger~ riders, std::vector~PlanPassenger~ waiting, Plan& out)
  }
  class TimelineEstimator {
    +static Timeline estimate(const CarModel&, const Plan&, int64_t now_ms)
  }
  class CarModel {
    +CarEvaluation evaluate(const Request&, int64_t seq) const
    +void assign(const Request&, int64_t seq)
    +void applyState(const StateMsg&)
    +int firstReachableFloor(int64_t now_ms) const
  }
  class FleetModel {
    +std::vector~CarEvaluation~ evaluate(const Request&) const
    +bool assign(const Request&, const std::string& elevator_id)
    +bool applyState(const StateMsg&, std::string& error)
  }
  class Allocator {
    <<abstract>>
    +virtual bool choose(const Request&, Decision& out) const
    +virtual bool commit(const Request&, const std::string& elevator_id)
    +void onState(const StateMsg&)
  }
  class FleetAllocator {
    #virtual size_t pick(const Request&, const std::vector~size_t~& candidates, const std::vector~CarEvaluation~&) const
  }
  class CostAllocator
  class RoundRobinAllocator
  class NearestAllocator
  class Controller {
    +bool configure(const FleetConfig&, Method, std::string& error)
    +bool onState(const StateMsg&, std::string& error)
    +bool choose(const Request&, Decision& out, std::string& error)
    +bool commit(const Request&, const std::string& elevator_id, std::string& error)
    +int handleRequest(const Request&, std::string& elevator_id, std::string& error)
    +Status status() const
  }
  class JsonCodec {
    +static bool parseConfig(const std::string& text, FleetConfig& out, std::vector~std::string~& errors)
    +static bool parseRequest(const std::string& text, Request& out, std::vector~std::string~& errors)
    +static bool parseState(const std::string& text, StateMsg& out, std::vector~std::string~& errors)
    +static std::string decision(const Decision&)
    +static std::string snapshot(const FleetModel&)
    +static std::string tables(const FleetModel&)
    +static std::string status(const Status&)
  }
  class HttpRouter {
    +HttpRouter(Controller& controller)
    +HttpReply route(const std::string& method, const std::string& path, const std::string& query, const std::string& body)
  }
  Allocator <|-- FleetAllocator
  FleetAllocator <|-- CostAllocator
  FleetAllocator <|-- RoundRobinAllocator
  FleetAllocator <|-- NearestAllocator
  FleetAllocator *-- FleetModel
  FleetModel *-- CarModel
  CarModel *-- MotionTable
  CarModel ..> AnchorResolver
  CarModel ..> StopPlanner
  CarModel ..> TimelineEstimator
  Controller *-- Allocator
  HttpRouter o-- Controller
  HttpRouter ..> JsonCodec
  FleetConfig *-- CarSpec
```

---

## 5. Classes: responsibility, public interface, exceptions (R11)

All Python value objects are `@dataclass(frozen=True, slots=True)`. Exceptions live in `elevator/errors.py`:

| Exception | Base | Raised when |
|---|---|---|
| `ElevatorError` | `Exception` | base of all project errors |
| `InvalidInputError(issues: list[ValidationIssue])` | `ElevatorError` | a file, message or GUI entry breaks the contract or a K§13 rule (D25) |
| `ValidationIssue(path: str, message: str)` | dataclass | one error, e.g. `building.elevators[1].initial_floor: not one of the elevator's floors` |
| `NotConfiguredError` | `ElevatorError` | allocator used before `configure` |
| `UnknownElevatorError` | `ElevatorError` | unknown `elevator_id`, or a car that does not serve `src` and `dst` (R71) |
| `NoEligibleCarError` | `ElevatorError` | no car serves both floors of a request (R69 should prevent it) |
| `PlanningError` | `ElevatorError` | the planner left passengers after 3 passes (bug guard) |
| `SimulationError` | `ElevatorError` | invariant broken: capacity, stall, too many retries, invalid local decision |
| `EspLinkError` | `ElevatorError` | HTTP timeout, connection error, non-200 status (caught by `EspAllocator`) |
| `InvalidResponseError` | `EspLinkError` | ESP answer is not a valid `Response` for this request |
| `CppCoreError` | `ElevatorError` | no compiler, compile failure, `alloc_cli` died or wrote invalid JSON |

### 5.1 Domain (`elevator/domain/`, `elevator/timeutil.py`)

| Class | Responsibility | Public interface | Invariants / errors |
|---|---|---|---|
| `timeutil` (module) | ms conversions | `to_ms(x: float) -> int`; `format_ms(ms: int) -> str`; `seconds(ms: int) -> float` | `format_ms` requires `ms >= 0` (`ValueError`) |
| `FloorSet` | a set of floors in either contract form | `from_wire(data: dict \| list) -> FloorSet`; `contains(floor: int) -> bool`; `min() -> int`; `max() -> int`; `span() -> int`; `floors: tuple[int, ...]` | sorted, unique, non-empty |
| `BoardingSpec` | boarding distribution in ms | fields `mean_ms, std_ms, min_ms: int` | `min_ms <= mean_ms` |
| `ElevatorSpec` | static data of one car | fields of 4.1 plus `max_persons: int`, `max_weight_kg: float`; `serves(src: int, dst: int) -> bool`; `serves_floor(floor: int) -> bool` | `capacity >= 1`, `initial_floor` in `floors` |
| `BuildingConfig` | validated configuration | fields of 4.1; `index_of(elevator_id: str) -> int`; `elevator(elevator_id: str) -> ElevatorSpec`; `servable(src: int, dst: int) -> bool`; `with_seed(seed: int) -> BuildingConfig` (also replaces `seed` in `raw`) | IDs unique; built only by `ConfigValidator.build`; `index_of`/`elevator` raise `UnknownElevatorError` |
| `Request` | one passenger call (K§9) | `from_wire(data: dict) -> Request`; `to_wire() -> dict` (`time_s = time_ms / 1000`) | `from_wire` assumes validated data |
| `Response` | allocation answer (K§10) | `from_wire(data: dict) -> Response`; `to_wire() -> dict` | exactly two keys on the wire |
| `ElevatorState` | state report (K§8) | `from_wire(data: dict) -> ElevatorState`; `to_wire() -> dict` (omits `persons`/`load_kg` when `None`) | `queue` is a tuple |

### 5.2 Files and validation (`elevator/files/`)

| Class / function | Responsibility | Public interface | Errors |
|---|---|---|---|
| `loads_strict` | JSON text -> Python value, rejecting duplicate keys, `NaN`, `Infinity` | `loads_strict(text: str, source: str) -> object` | `InvalidInputError` |
| `ConfigValidator` | every schema rule (types, required, no extra key, minimums, enum, `minLength`, `uniqueItems`), K§13.1-5 and 7, D16, D18, [C9] | `validate(data: object) -> list[ValidationIssue]`; `build(data: dict) -> BuildingConfig` | `build` raises `InvalidInputError` if `validate` is not empty |
| `load_config` | read + validate + build | `load_config(path: Path) -> BuildingConfig` | `InvalidInputError`, `OSError` |
| `MessageValidator` | `Request`, `Response`, `ElevatorState` rules incl. K§13.6 and K§13.8 | `request(data: object, config: BuildingConfig) -> list[ValidationIssue]`; `response(data: object, request: Request, config: BuildingConfig) -> list[ValidationIssue]`; `state(data: object, config: BuildingConfig) -> list[ValidationIssue]` | none (returns issues) |
| `RequestsCsvReader` | `requests.csv` -> requests: exact header (R58), 4 cells per row, unique non-empty IDs, no `-retry\d+` suffix, `time_s` finite and >= 0, `src`/`dst` match `-?\d+`, K§13.6, non-decreasing time (ties accepted in any order, processed in file order, D24) | `read(path: Path, config: BuildingConfig) -> list[Request]` | `InvalidInputError` listing all bad rows |
| `RequestsCsvWriter` | requests -> CSV (R57-R59), times with `format_ms` | `write(path: Path, requests: Sequence[Request]) -> None` | `OSError` |
| `OutputRow` | one `output.csv` row | fields of 4.1; `to_cells() -> list[str]` | `event` in `ASSIGN, PICKUP, DROPOFF` |
| `OutputCsvWriter` | rows -> `output.csv` (R60, D24), rows already in time/occurrence order | `write(path: Path, rows: Sequence[OutputRow]) -> None` | `OSError` |
| `OutputCsvReader` | `output.csv` -> rows (for metrics on any contract file) | `read(path: Path) -> list[OutputRow]` | `InvalidInputError` |
| `TrafficSettings`, `load_traffic` | D19 settings: keys `profile`, `duration_s`, `num_requests`, all optional, nothing else | `load_traffic(path: Path \| None) -> TrafficSettings`; `shares() -> tuple[float, float, float]` | `InvalidInputError` (unknown key, bad enum, `duration_s <= 0`, `num_requests` not in 1..100000) |
| `MessageLog` | record / read the message sequence (§7.4) | `open_for_write(path: Path) -> MessageLog`; `write_config(method: str, raw_config: dict) -> None`; `write_state(state: ElevatorState) -> None`; `write_request(request: Request, committed: str, decision: Decision) -> None`; `read(path: Path) -> list[dict]`; `close() -> None` | `OSError` |

Number rules in both languages (D25): `true`/`false` are never numbers; integers accept JSON numbers with zero
fraction (`3.0`, JSON Schema 2020-12) and reject others; text in numeric fields is an error.

### 5.3 Generator (`elevator/gen/`)

| Class | Responsibility | Public interface | Errors |
|---|---|---|---|
| `RequestGenerator` | algorithm 2.13 | `RequestGenerator(config: BuildingConfig, traffic: TrafficSettings)`; `generate() -> list[Request]` | `InvalidInputError` if a needed trip list is empty |

### 5.4 Allocation core (`elevator/core/`)

| Class | Responsibility | Public interface | Invariants / errors |
|---|---|---|---|
| `MotionTable` | travel and brake times per distance (2.2) | `MotionTable(speed_milli: int, accel_milli: int, span: int)`; `travel_ms(k: int) -> int`; `brake_ms(k: int) -> int`; `to_wire() -> dict` (`{"travel_ms": [...], "brake_ms": [...]}`) | non-decreasing in `k`; `ValueError` if `k` outside `0..span` |
| `MotionState` | where the car is, for planning | `stopped(floor: int) -> MotionState`; `moving_from(floor: int, t0_ms: int, target: int) -> MotionState`; fields | `target != floor` when moving |
| `Anchor` | `(p, d, stopped)` | fields `floor: int`, `direction: int` (+1/-1), `stopped: bool` | `direction != 0` |
| `AnchorResolver` | rules 2.3 | `resolve(state: MotionState, now_ms: int, table: MotionTable, floors: FloorSet, reference_queue: Sequence[int], newcomer: PlanPassenger \| None) -> Anchor` (static) | pure |
| `PlanPassenger` | passenger as seen by the planner | fields `pid: str`, `src: int`, `dst: int`, `seq: int` | `src != dst` |
| `PlannedStop`, `Plan` | planner output | `Plan.stops: tuple[PlannedStop, ...]`; `Plan.queue() -> list[int]`; `Plan.EMPTY` | every `src` before its `dst` |
| `StopPlanner` | rules 2.4 | `plan(anchor: Anchor, riders: Sequence[PlanPassenger], waiting: Sequence[PlanPassenger]) -> Plan` (static) | pure; `PlanningError` |
| `Timeline` | estimate result | fields of 4.2 | - |
| `TimelineEstimator` | rules 2.6 | `estimate(car: CarModel, plan: Plan, now_ms: int) -> Timeline` (static) | pure; reads `CarModel` read-only properties |
| `ModelPhase` | enum `IDLE, OPENING, AT_FLOOR, MOVING`; module `core/phase.py` (avoids an import cycle between `car_model` and `timeline`), re-exported by `car_model` | - | - |
| `CarModel` | the algorithm's belief about one car (2.5) and its evaluation (2.7) | `CarModel(spec: ElevatorSpec, table: MotionTable)`; read-only properties `elevator_id, spec, phase, floor, t0_ms, target, t_open_ms, exchange_end_ms, riders, waiting, plan`; `motion_state() -> MotionState`; `first_reachable_floor(now_ms: int) -> int`; `evaluate(request: Request, seq: int) -> CarEvaluation`; `assign(request: Request, seq: int) -> None`; `apply_state(state: ElevatorState) -> None`; `copy() -> CarModel`; `snapshot() -> dict` (§7.1); counters `queue_mismatches`, `persons_mismatches` | `plan` always recomputed, never patched (D7); `evaluate` does not change `self` |
| `CarEvaluation` | one car's evaluation for one request | fields of 4.2; `to_wire() -> dict` | non-eligible: `cost_ms`, `distance`, `arrival_ms` are `None`, `queue` empty, `capacity_ok` false |
| `FleetModel` | all `CarModel`s, assignment counter `seq`, routing of states | `FleetModel(config: BuildingConfig)`; `cars`; `car(elevator_id: str) -> CarModel`; `evaluate(request: Request) -> tuple[CarEvaluation, ...]`; `candidates(evaluations: Sequence[CarEvaluation]) -> tuple[tuple[CarEvaluation, ...], bool]` (candidates, overflow); `assign(request: Request, elevator_id: str) -> None`; `apply_state(state: ElevatorState) -> None`; `snapshot() -> list[dict]`; `tables() -> list[dict]`; `stats() -> dict` | `UnknownElevatorError`, `NoEligibleCarError` |
| `Decision` | result of `choose` | fields of 4.2; `to_wire() -> dict` (§7.1, without `source`, `local_elevator_id`, `rtt_ms`) | `source` in `pc`, `esp`, `pc_fallback` |
| `Allocator` (ABC) | the one allocation interface (D10, D22) | `name: str`; `configure(config: BuildingConfig) -> None`; `on_state(state: ElevatorState) -> None`; `choose(request: Request) -> Decision`; `commit(request: Request, elevator_id: str) -> None`; `stats() -> dict` | `choose` never changes the local model; the engine always calls `commit` right after `choose`; `NotConfiguredError` |
| `FleetAllocator` (abstract) | shared logic of the three methods (template method) | implements `Allocator`; `fleet: FleetModel`; protected `_pick(request: Request, candidates: Sequence[CarEvaluation]) -> CarEvaluation`; `_after_commit(elevator_id: str) -> None` (default no-op) | - |
| `CostAllocator` | rule 2.8 cost | `name = "cost"`; `_pick` | - |
| `RoundRobinAllocator` | rule 2.8 round robin | `name = "round_robin"`; `_pick`; `_after_commit` | `_last_index` in `-1..n-1` |
| `NearestAllocator` | rule 2.8 nearest | `name = "nearest"`; `_pick` | - |
| `make_allocator` | factory from method name | `make_allocator(method: str) -> FleetAllocator` | `ValueError` on unknown name |
| `RecordingAllocator` | decorator writing every call to a `MessageLog` | `RecordingAllocator(inner: Allocator, log: MessageLog, method: str)`; `Allocator` methods (logs config, states, and each request with the committed car and the decision) | delegates errors |

### 5.5 Simulator (`elevator/sim/`)

| Class | Responsibility | Public interface | Invariants / errors |
|---|---|---|---|
| `Passenger` | one person across retries | fields of 4.3; `current_request(time_ms: int) -> Request`; `start_retry(time_ms: int) -> Request` (increments `retries`, new `request_id`); `to_plan() -> PlanPassenger` | `first_assign_ms` set once; `SimulationError` after 10 000 retries (`RETRY_BUG_GUARD`, bug guard only, 2.11) |
| `BoardingSampler` | draws of 2.12 | `BoardingSampler(seed: int)`; `next_z() -> float`; `boarding_ms(spec: BoardingSpec, z: float) -> int` (static) | result `>= min_ms` |
| `EventKind`, `Event` | queued events | fields of 4.3 | - |
| `EventQueue` | ordering of 2.10 on `heapq` | `push(event: Event) -> None`; `pop() -> Event`; `peek_time() -> int \| None`; `__len__() -> int` | stable for equal keys (`seq`) |
| `ScheduleEvent`, `StateReport`, `PassengerEvent`, `RetryNeeded` | effects returned by `SimCar` | fields of 4.3 | - |
| `SimCar` | physics, doors and passengers of one car (2.9) | `SimCar(spec: ElevatorSpec, table: MotionTable, index: int)`; `phase`; `epoch`; `persons() -> int`; `queue() -> list[int]`; `assign(passenger: Passenger, now_ms: int) -> list[Effect]`; `handle(event: Event) -> list[Effect]` (stale epoch -> `[]`); `hold_door(now_ms: int) -> list[Effect]`; `view(now_ms: int) -> CarView` | `persons() <= capacity` else `SimulationError` |
| `CarView` | display data (D9 panel) | fields of 4.3; position and speed from the float formulas of annex A (display only) | - |
| `SimulationEngine` | event loop, passengers, rows, allocator calls (2.10, 2.11) | `SimulationEngine(config: BuildingConfig, allocator: Allocator)` (calls `allocator.configure`); `now_ms`; `load_requests(requests: Sequence[Request]) -> None` (draws `z` in file order); `add_request(request: Request) -> None` (live, `time_ms >= now_ms`); `hold_door(elevator_id: str) -> str` (message); `run_until(time_ms: int) -> None`; `run_to_completion() -> RunResult`; `snapshot() -> EngineSnapshot`; `rows` | never reads a real clock (D23); `SimulationError`, `UnknownElevatorError` |
| `EngineSnapshot`, `RunResult` | read models for GUI and CLI | fields of 4.3 | immutable |
| `RunMetrics` | metric values (2.14) | fields of 4.3; `to_dict() -> dict` | - |
| `MetricsCalculator` | 2.14 from rows | `compute(rows: Sequence[OutputRow]) -> RunMetrics` (static) | `InvalidInputError` if a delivered ID lacks PICKUP |

### 5.6 Experiments (`elevator/experiments/`)

| Class | Responsibility | Public interface | Errors |
|---|---|---|---|
| `ExperimentRunner` | D12 grid, local allocators only | constructor of 4.3; `run() -> list[dict]` (one dict per run: profile, load, seed, method, metrics); `summarize(runs: Sequence[dict]) -> dict` (means per cell + paired comparisons); `write(out_dir: Path, runs: Sequence[dict], summary: dict) -> None` (`compare.csv`, `summary.json`, `summary.md`) | `InvalidInputError` |
| `PairedComparison` | paired difference and 95 % interval (2.14) | `compute(baseline: Sequence[float], method: Sequence[float]) -> dict` (`mean_diff_s`, `std_s`, `ci_low_s`, `ci_high_s`, `n`) (static) | `ValueError` if lengths differ or `n < 2` |

Load and profile come from the file name `<profile>_<load>.json` in `--traffic-dir`. Default traffic files
(tunable once, before looking at the ranking, D12): `light` = 40 requests in 600 s, `heavy` = 150 requests in 600 s **[C8]**.

### 5.7 Remote link and equivalence (`elevator/remote/`)

| Class | Responsibility | Public interface | Errors |
|---|---|---|---|
| `HttpEspLink` | HTTP client for the ESP API (§7.2), `urllib.request` | `HttpEspLink(address: str, timeout_s: float = 1.0, retries: int = 1)` (`"192.168.4.1"` -> `http://192.168.4.1`); `post_config(raw_config: dict, method: str) -> None`; `post_request(request: Request) -> tuple[dict, float]` (body, round trip ms); `post_state(state: ElevatorState) -> None`; `get_status() -> dict` | `EspLinkError` after timeout + one retry |
| `EspAllocator` | remote allocation with parallel PC copy and fallback (D10) | `EspAllocator(local: FleetAllocator, link: HttpEspLink, remote_method: str \| None = None, log: TextIO \| None = None)` (`remote_method`: method sent to the ESP, default the local one; another value is a test hook that makes the ESP disagree; `log`: default stderr); `Allocator` methods; `mode -> str` (`esp` or `pc_fallback`); `fallback_reason -> str \| None`; `pending_request_id` (read by the GUI); `stats()` adds `answers`, `mismatches`, `rtt_ms_mean`, `rtt_ms_max`, `fallback_reason` | never raises link errors: switches to fallback for the rest of the run, logs the reason on stderr |
| `CppBuilder` | compile `build/alloc_cli` when missing or older than any C++ source | `CppBuilder(repo_root: Path, compiler: str \| None = None)`; `find_compiler() -> str \| None` (`$CXX`, then `clang++`, `c++`, `g++`); `ensure_built() -> Path` | `CppCoreError` |
| `CppCoreProcess` | owns the `alloc_cli` subprocess; one call at a time (lock) | `CppCoreProcess(binary: Path)`; `start() -> None`; `call(command: dict) -> dict`; `http(method: str, path: str, query: str, body: str) -> tuple[int, str]`; `close() -> None`; context manager | `CppCoreError` |
| `FakeEspServer` | ESP HTTP API on the PC, forwarding to `alloc_cli` (D29) | constructor of 4.4 (default host `127.0.0.1`, port 8080, `verbose=False`; binds in the constructor, so a busy port raises `OSError` at once; `ValueError` for negative `delay_ms` or `stop_after`); `address -> tuple[str, int]`; `start_in_thread() -> tuple[str, int]`; `serve_forever() -> None`; `shutdown() -> None` | `delay_ms` delays every reply; after `stop_after` answered `/request`, closes every new connection without replying |
| `CoreDriver` (Protocol) | one target of a replay | `configure(method: str, raw_config: dict) -> None`; `state(state: dict) -> None`; `decide(request: dict, committed: str) -> dict` (decision wire, then commit of `committed`); `snapshot() -> list[dict] \| None`; `tables() -> list[dict] \| None` | `ElevatorError` |
| `PythonCoreDriver` | `make_allocator(method)` | as `CoreDriver` | - |
| `CppCoreDriver` | `alloc_cli` commands `config/state/choose/commit/snapshot/tables` | as `CoreDriver` | `CppCoreError` |
| `BoardDriver` | the board (or the fake ESP) through the HTTP API of §7.2 (T21): `POST /config`, `POST /state`, `POST /request`, then the full decision read from `GET /status` (`last_decision`) | `BoardDriver(link: HttpEspLink)`; `CoreDriver` methods; `round_trips_ms -> list[float]` (one per `POST /request`). `decide` ignores `committed`: the board commits its own choice, so a different choice shows up as a decision difference. `snapshot()` and `tables()` return `None` (not exposed by the board, not compared) | `EspLinkError`; `InvalidResponseError` if `last_decision` is not for this request or disagrees with the `/request` reply |
| `SequenceReplayer` | replay §7.4 lines on two drivers, compare after each line | `SequenceReplayer(reference: CoreDriver, candidate: CoreDriver)`; `replay(lines: Sequence[dict]) -> ReplayReport` (`ok: bool`, `steps: int`, `first_difference: str \| None`) | - |

### 5.8 GUI (`elevator/gui/`, `web/`)

| Class | Responsibility | Public interface | Notes |
|---|---|---|---|
| `LiveSession` | active object: only its thread touches the engine; publishes an immutable snapshot about 20 times per second | `LiveSession(engine: SimulationEngine, allocator: Allocator, results_path: Path, catalog: ScenarioCatalog \| None = None, scenario: str = "")`; `from_catalog(catalog, method, scenario, results_path) -> LiveSession` (class method); `options() -> dict` (methods, speeds, scenarios, `can_reset`); `reset(method: str, scenario: str) -> None` (restart from time 0, built in the loop thread; `InvalidInputError` without catalog or for an unknown method); `results() -> dict \| None` (`summary.json`); `start() -> None`; `stop() -> None`; `latest_snapshot() -> dict` (§7.3); `submit(src: int, dst: int) -> str` (validates K§13.6 with `MessageValidator`, allocates ID `W<n>` not used by the file, queues the command; `InvalidInputError`); `control(action: str, speed: int \| None) -> None` (`play`, `pause`, `speed` with 1, 5, 20; `ValueError`); `hold_door(elevator_id: str) -> str` (message) | loop every 50 ms: drain the command queue, then if playing `engine.run_until(now + min(wall_dt, 200 ms) * speed)`; a slow ESP blocks only this thread (D10) |
| `ScenarioCatalog`, `Scenario` | scenarios offered by the GUI start panel: empty building, the `--requests` file, every `configs/traffic/*.json` (generated with the configuration seed, as `generate` does) | `ScenarioCatalog(config: BuildingConfig, requests_path: Path \| None = None, traffic_dir: Path \| None = None, allocator_factory: Callable[[str], Allocator] = make_allocator)`; `default_name() -> str`; `scenarios() -> list[Scenario]` (`name`, `label`); `requests(name: str) -> list[Request]`; `build(method: str, name: str) -> tuple[SimulationEngine, Allocator]` | `serve --esp` passes a factory that creates a new `EspAllocator`, so a restart also retries the ESP after a fallback; `InvalidInputError` for an unknown scenario or method |
| `snapshot.py` | builds the §7.3 dictionaries (`building_dict`, `car_dict`, `waiting_dict`, `decision_dict`, `row_dict`, `cars_and_waiting`) and `LiveMetrics` (metrics of delivered passengers, cached by row count) | module functions | - |
| `GuiServer` | `ThreadingHTTPServer` bound to `127.0.0.1` (D27) | `GuiServer(session: LiveSession, web_dir: Path, port: int)`; `serve_forever() -> None`; `shutdown() -> None` | serves only whitelisted files of `web/` |
| `ApiHandler` | routes of §7.3 | `do_GET() -> None`; `do_POST() -> None` | JSON errors with status 400 or 404 |
| `web/app.js` | polls `/api/state` every 200 ms; draws shafts, cars, waiting/riding passengers, queues, sensor panel (position, speed, load, door phase), last decision with each car's cost, speed buttons, request form (keypad, R29), door-blocked buttons, ESP/PC banner, result bar chart from `/api/results` in plain SVG | - | no library, no CDN |

### 5.9 C++ library (`cpp/ElevatorCore/src/`) and executables

Same algorithm classes as 5.4, same names, same rules; `int64_t` for every time. Differences are only idiomatic:
errors are returned (`bool` + `std::string& error` or `std::vector<std::string>& errors`), never thrown.

| File / class | Responsibility | Public interface | Notes |
|---|---|---|---|
| `types.h`: `CarSpec`, `FleetConfig`, `Request`, `StateMsg`, `PlanPassenger`, `PlannedStop`, `Plan`, `Anchor`, `MotionState`, `Timeline`, `CarEvaluation`, `Decision`, `Method` | plain structs mirroring the Python value objects | fields as in 4.2 / 4.5; `StateMsg` has `has_persons`, `persons`, `has_load`, `load_kg` | `Method { Cost, RoundRobin, Nearest }` |
| `motion.h`: `MotionTable` | 2.2 | `MotionTable(int64_t speed_milli, int64_t accel_milli, int span)`; `int64_t travel_ms(int k) const`; `int64_t brake_ms(int k) const` | formula order exactly as 2.2 |
| `stop_planner.h`: `AnchorResolver`, `StopPlanner` | 2.3, 2.4 | `static Anchor AnchorResolver::resolve(const MotionState&, int64_t now_ms, const MotionTable&, const CarSpec&, const std::vector<int>& reference_queue, const PlanPassenger* newcomer)`; `static bool StopPlanner::plan(const Anchor&, std::vector<PlanPassenger> riders, std::vector<PlanPassenger> waiting, Plan& out)` | `false` = planning error |
| `timeline.h`: `TimelineEstimator` | 2.6 | `static Timeline estimate(const CarModel&, const Plan&, int64_t now_ms)` | `Timeline` maps are `std::vector<std::pair<std::string,int64_t>>` in plan order |
| `car_model.h`: `CarModel` | 2.5, 2.7 | `CarModel(const CarSpec&)`; `CarEvaluation evaluate(const Request&, int64_t seq) const`; `void assign(const Request&, int64_t seq)`; `void applyState(const StateMsg&)`; `int firstReachableFloor(int64_t now_ms) const`; getters | copyable (value semantics) |
| `fleet_model.h`: `FleetModel` | as Python | `explicit FleetModel(const FleetConfig&)`; `std::vector<CarEvaluation> evaluate(const Request&) const`; `bool candidates(const std::vector<CarEvaluation>&, std::vector<size_t>& out, bool& overflow) const`; `bool assign(const Request&, const std::string& elevator_id, std::string& error)`; `bool applyState(const StateMsg&, std::string& error)`; `const std::vector<CarModel>& cars() const` | `seq` counter inside |
| `allocators.h`: `Allocator`, `FleetAllocator`, `CostAllocator`, `RoundRobinAllocator`, `NearestAllocator`, `makeAllocator(Method, const FleetConfig&)` | as Python | `virtual bool choose(const Request&, Decision& out, std::string& error) const`; `virtual bool commit(const Request&, const std::string& elevator_id, std::string& error)`; `bool onState(const StateMsg&, std::string& error)`; `const FleetModel& fleet() const` | returns `std::unique_ptr<FleetAllocator>` |
| `controller.h`: `Controller` | ESP application state: configured flag, method, allocator, last message time, idempotency map `request_id -> (canonical body, elevator_id)`, counters, last decision | `bool configure(const FleetConfig&, Method, std::string& error)` (full reset); `bool onState(const StateMsg&, bool& duplicate, std::string& error)`; `bool choose(...)`, `bool commit(...)` (equivalence); `int handleRequest(const Request&, const std::string& canonical_body, std::string& elevator_id, std::string& error)` (returns HTTP status: 200, 400, 409); `Status status() const` | rejects messages older than the last one (400) |
| `json_codec.h`: `JsonCodec` | the only ArduinoJson user; strict parsing with the rules of 5.2; serialization of §7.1 objects | `parseConfig`, `parseRequest`, `parseState` (text -> struct + errors); `decision`, `snapshot`, `tables`, `status`, `response`, `errors` (struct -> text) | defines `ARDUINOJSON_USE_DOUBLE 1` and `ARDUINOJSON_USE_LONG_LONG 1` before the include; body limit 8 KB |
| `http_router.h`: `HttpRouter`, `HttpReply{int status; std::string body;}` | §7.2 routes, shared by firmware and fake ESP | `explicit HttpRouter(Controller&)`; `HttpReply route(const std::string& method, const std::string& path, const std::string& query, const std::string& body)` | 404 unknown path, 405 wrong method, 413 body too large |
| `tools/alloc_cli.cpp` | stdin/stdout JSON-lines loop (§7.1) | `int main()` | one reply line per input line, flushes after each |
| `firmware/elevator_esp32/elevator_esp32.ino` | `setup()`: `Serial` 115200, `WiFi.softAP(AP_SSID, AP_PASSWORD)` from `secrets.h`, `WebServer` on port 80 with `onNotFound` -> `HttpRouter::route(method, uri, query rebuilt from server.args() except "plain", server.arg("plain"))`, `server.send(status, "application/json", body)`; logs each request with `micros()` compute time and free heap, flashes the RGB LED on each decision (non-blocking); `loop()`: `server.handleClient()` | - | no algorithm code in the sketch; address fixed with `WiFi.softAPConfig` to `192.168.4.1` |

---

## 6. Sequence diagrams

### 6.1 One request handled locally (cost method), golden request R1

```mermaid
sequenceDiagram
  participant EQ as EventQueue
  participant SE as SimulationEngine
  participant CA as CostAllocator
  participant FM as FleetModel
  participant CM as CarModel
  participant TE as TimelineEstimator
  participant SC as SimCar
  participant OW as OutputRow list

  SE->>EQ: pop()  [REQUEST R1, t=3100]
  SE->>CA: choose(Request R1)
  CA->>FM: evaluate(R1)
  loop each car in config order
    FM->>CM: evaluate(R1, seq)
    Note over CM: before = estimate(fresh plan)<br/>copy.assign(R1): AnchorResolver + StopPlanner
    CM->>TE: estimate(copy, copy.plan, 3100)
    TE-->>CM: Timeline (dropoff R1 = 22217)
    CM-->>FM: CarEvaluation(E1, cost 19117) / E2 not eligible
  end
  CA->>FM: candidates(evaluations)
  FM-->>CA: [E1], overflow=false
  CA->>CA: _pick() -> E1
  CA-->>SE: Decision(R1 -> E1, source=pc)
  SE->>SE: check E1 serves 0 and 7 (R71)
  SE->>OW: ASSIGN R1 3.100 E1
  SE->>CA: commit(R1, E1)
  CA->>FM: assign(R1, E1)
  FM->>CM: assign(R1, seq)  [IDLE -> OPENING, t_open 5100]
  SE->>SC: assign(passenger R1, 3100)
  SC-->>SE: [ScheduleEvent(DOORS_OPENED, 5100, epoch)]
  SE->>EQ: push(DOORS_OPENED E1 5100)
```

### 6.2 One request handled by the ESP, with fallback

```mermaid
sequenceDiagram
  participant SE as SimulationEngine
  participant EA as EspAllocator
  participant LA as CostAllocator (local copy)
  participant HL as HttpEspLink
  participant ESP as ESP32 HttpRouter/Controller

  SE->>EA: choose(Request Rk)
  EA->>LA: choose(Rk)
  LA-->>EA: local Decision (E2, costs, queues)
  alt mode == esp
    EA->>HL: post_request(Rk)
    HL->>ESP: POST /request {request_id,time_s,src,dst}
    alt valid answer within 1 s
      ESP-->>HL: 200 {request_id, elevator_id}
      HL-->>EA: (body, rtt_ms)
      EA->>EA: MessageValidator.response (id, known car, serves src and dst)
      opt ESP car != local car
        EA->>EA: mismatches += 1 (ESP choice is followed)
      end
      EA-->>SE: Decision(elevator=ESP car, source=esp, local_elevator_id, rtt_ms)
    else timeout, then one retry also fails (or invalid answer)
      HL->>ESP: POST /request (retry, same request_id: ESP answers idempotently)
      HL-->>EA: EspLinkError
      EA->>EA: mode = pc_fallback, fallback_reason, log on stderr
      EA-->>SE: local Decision (source=pc_fallback)
    end
  else mode == pc_fallback
    EA-->>SE: local Decision (source=pc_fallback)
  end
  SE->>EA: commit(Rk, chosen car)
  EA->>LA: commit(Rk, chosen car)
  Note over SE,ESP: Every StateReport goes to EA.on_state: LA.on_state, then POST /state while mode == esp<br/>(a failed POST /state also switches to pc_fallback). The GUI banner reads EA.mode.
```

### 6.3 One stop: doors open, exchange, departure (annex B)

```mermaid
sequenceDiagram
  participant EQ as EventQueue
  participant SE as SimulationEngine
  participant SC as SimCar
  participant AL as Allocator
  participant CM as CarModel

  SE->>EQ: pop() [ARRIVAL E1 at 7, t=20217]
  SE->>SC: handle(ARRIVAL)
  SC-->>SE: [ScheduleEvent(DOORS_OPENED, 22217)]
  SE->>EQ: pop() [DOORS_OPENED E1, t=22217]
  SE->>SC: handle(DOORS_OPENED)
  Note over SC: exits first (DROPOFF), then boarders in assignment order up to capacity (PICKUP),<br/>others -> refused; exchange_end = t + sum(boarding_ms); replan
  SC-->>SE: [PassengerEvent(DROPOFF R1 22217), StateReport(E1, 22.217, floor 7, queue [7, ...], persons, load_kg), ScheduleEvent(CLOSE_START)]
  SE->>SE: append DROPOFF row
  SE->>AL: on_state(state: doors fully open)
  AL->>CM: apply_state  [exchange at 7, AT_FLOOR, exchange_end]
  SE->>EQ: pop() [CLOSE_START] -> SC.handle -> ScheduleEvent(CLOSED, +door_close_ms)
  SE->>EQ: pop() [CLOSED]
  SE->>SC: handle(CLOSED)
  alt plan not empty
    SC-->>SE: [RetryNeeded(p) for each refused, StateReport(floor 7, queue [next...]), ScheduleEvent(ARRIVAL)]
    SE->>AL: on_state(departure)
    AL->>CM: apply_state [board-or-forget at 7, MOVING since t]
    SE->>EQ: push(RETRY p at t)  [class 1: after car events, before new requests]
  else nothing to do
    SC-->>SE: [StateReport(floor 7, queue [])]
    SE->>AL: on_state(idle)
    AL->>CM: apply_state [IDLE at 7]
  end
```

### 6.4 Equivalence test on a recorded sequence (D1, D30)

```mermaid
sequenceDiagram
  participant T as test_cpp_sequences
  participant SR as SequenceReplayer
  participant PD as PythonCoreDriver
  participant CD as CppCoreDriver
  participant CP as CppCoreProcess (alloc_cli)

  T->>SR: replay(MessageLog.read(messages.jsonl))
  SR->>PD: configure(method, raw_config)
  SR->>CD: configure(method, raw_config)
  CD->>CP: {"cmd":"config",...}
  SR->>SR: compare tables()
  loop each line
    alt state line
      SR->>PD: state(s)
      SR->>CD: state(s)
    else request line
      SR->>PD: decide(request, committed)
      SR->>CD: decide(request, committed)
      CD->>CP: {"cmd":"choose"} then {"cmd":"commit"}
      SR->>SR: compare decision wire (car, overflow, per-car cost_ms, distance, arrival_ms, queue)
    end
    SR->>SR: compare snapshot() of both
  end
  SR-->>T: ReplayReport(ok, steps, first_difference)
```

### 6.5 Live request from the GUI

```mermaid
sequenceDiagram
  participant BR as Browser (app.js)
  participant AH as ApiHandler
  participant LS as LiveSession
  participant SE as SimulationEngine

  BR->>AH: POST /api/request {"src":0,"dst":5}
  AH->>LS: submit(0, 5)
  LS->>LS: MessageValidator.request (K§13.6), new ID W1, queue command
  LS-->>AH: "W1"
  AH-->>BR: 200 {"request_id":"W1"}
  Note over LS: loop thread, next tick
  LS->>SE: add_request(Request W1 at now_ms)
  LS->>SE: run_until(now + dt * speed)
  LS->>LS: publish snapshot (dict)
  BR->>AH: GET /api/state (every 200 ms)
  AH->>LS: latest_snapshot()
  AH-->>BR: 200 snapshot JSON
```

---

## 7. Exact interfaces

### 7.1 Python <-> C++: `alloc_cli` JSON-lines protocol (D1, D29, D30)
One JSON object per input line, exactly one JSON object per output line (flushed). Failure: `{"ok":false,"error":"..."}`
(or `"errors":[...]` for validation). Contract objects inside commands are exactly the wire objects of K§4-K§10.

| `cmd` | Other input fields | Successful reply |
|---|---|---|
| `config` | `method` (`cost`, `round_robin`, `nearest`), `config` (SimulationConfig) | `{"ok":true}` |
| `state` | `state` (ElevatorState) | `{"ok":true,"duplicate":false}` |
| `choose` | `request` (Request) | `{"ok":true,"decision":DECISION}` (no state change) |
| `commit` | `request`, `elevator_id` | `{"ok":true}` |
| `snapshot` | - | `{"ok":true,"cars":[CAR_SNAPSHOT, ...]}` |
| `tables` | - | `{"ok":true,"cars":[{"elevator_id":"E1","travel_ms":[...],"brake_ms":[...]}, ...]}` |
| `plan` | `anchor` `{"floor","direction","stopped"}`, `riders` `[{"pid","src","dst","seq"}]`, `waiting` (same) | `{"ok":true,"stops":[{"floor":7,"exits":["a"],"boards":[]}, ...]}` (planner unit equivalence) |
| `http` | `method`, `path`, `query` (string, may be empty), `body` (string) | `{"ok":true,"status":200,"body":"<reply text>"}` (used by the fake ESP) |
| `quit` | - | process exits with code 0 |

```
DECISION = {"request_id":"R2","elevator_id":"E2","overflow":false,
            "cars":[{"elevator_id":"E1","eligible":true,"capacity_ok":true,"cost_ms":52851,"distance":1,"arrival_ms":62701,"queue":[7,0,12]},
                    {"elevator_id":"E2","eligible":true,"capacity_ok":true,"cost_ms":31133,"distance":10,"arrival_ms":40983,"queue":[0,12]}]}
CAR_SNAPSHOT = {"elevator_id":"E1","phase":"MOVING","floor":0,"t0_ms":8800,"target":7,"t_open_ms":null,
                "exchange_end_ms":null,"queue":[7],"riders":["R1"],"waiting":[],"queue_mismatches":0,"persons_mismatches":0}
```
Snapshot fields that do not apply to the phase are `null` (IDLE: `t0_ms`; OPENING: `t_open_ms`; AT_FLOOR:
`t_open_ms`, `exchange_end_ms`; MOVING: `t0_ms`, `target`). `riders` and `waiting` are request IDs in assignment
order. Python produces the same dictionaries with `FleetModel.snapshot()`, `FleetModel.tables()` and
`Decision.to_wire()`, so comparison is plain dictionary equality. Integers only: no float in any compared field.

**Equivalence procedure** (`SequenceReplayer`): `configure` both, compare `tables`; then for each recorded line:
`state` -> both, `request` -> `decide` on both (choose, compare decision wire, commit the recorded `committed` car);
after every line compare `snapshot`. Stop at the first difference and report line number, field path and both values.

### 7.2 ESP HTTP API (D10, D11, D25) - identical on firmware and fake ESP (`HttpRouter`)

| Request | Body | Replies |
|---|---|---|
| `POST /config?method=cost` (`method` optional, default `cost`) | SimulationConfig | 200 `{"ok":true,"method":"cost","elevators":2}`; 400 `{"ok":false,"errors":[...]}`. Resets everything (allocator, idempotency map, counters) |
| `POST /request` | Request | 200 `{"request_id":"R1","elevator_id":"E1"}` (exactly the contract `Response`); same `request_id` with identical body: same reply, counted in `duplicates`, not committed twice; same ID with another body, invalid body, K§13.6 failure, time earlier than last message: 400; not configured: 409 |
| `POST /state` | ElevatorState | 200 `{"ok":true,"duplicate":false}`; 400 invalid / unknown elevator; 409 not configured |
| `GET /status` | - | 200 `{"configured":true,"method":"cost","requests":12,"duplicates":0,"states":30,"errors":0,"queue_mismatches":0,"persons_mismatches":0,"last_decision":DECISION or null}` |

Network: ESP soft access point only (D11), address `192.168.4.1`, port 80. The fake ESP listens on `127.0.0.1:8080`.
Client side: timeout 1 s, one retry, then fallback (D10). Target round trip < 500 ms (measured, reported).

### 7.3 GUI API (`GuiServer`, `127.0.0.1` only)

| Request | Body | Reply |
|---|---|---|
| `GET /` and `GET /static/{index.html, app.js, style.css}` | - | files from `web/` |
| `GET /api/state` | - | snapshot below |
| `GET /api/options` | - | `{"methods":[...],"speeds":[1,5,20],"scenarios":[{"name","label"}...],"can_reset":bool}` (start panel) |
| `GET /api/results` | - | `results/summary.json` or 404 `{"error":"run compare first"}` |
| `POST /api/request` | `{"src":int,"dst":int}` | 200 `{"request_id":"W1"}`; 400 `{"error":"..."}` (D25, run continues) |
| `POST /api/control` | `{"action":"play"}`, `{"action":"pause"}`, `{"action":"speed","speed":1\|5\|20}` | 200 `{"ok":true}`; 400 |
| `POST /api/hold_door` | `{"elevator_id":"E1"}` | 200 `{"ok":true,"message":"..."}`; 400 |
| `POST /api/reset` | `{"method":"cost","scenario":"<name from /api/options>"}` | 200 `{"ok":true}` (restart from time 0); 400 |

Snapshot keys: `time_s`, `playing`, `speed`, `method`, `scenario`, `mode` (`pc`, `esp`, `pc_fallback`), `fallback_reason`,
`waiting_for_esp`, `esp` (`answers`, `mismatches`, `rtt_ms_mean`, `rtt_ms_max`, or null), `building`
(`name`, `floors`, `lobby`), `cars[]` (`id`, `floors`, `position`, `floor`, `direction`, `speed`, `phase`,
`doors` in `closed|opening|open|closing`, `persons`, `load_kg`, `capacity`, `queue`, `riders[]{id,dst}`),
`waiting[]` (`id`, `src`, `dst`, `elevator_id`, `since_s`, `refused`), `last_decision` (`request_id`,
`elevator_id`, `source`, `overflow`, `cars[]{elevator_id, eligible, capacity_ok, cost_s, distance}`; `distance`
explains the `nearest` method), `metrics` (`delivered`, `mean_total_s`, `mean_wait_s`, `retries`),
`queue_mismatches`, `log` (last 20 output rows), `error` (message of an error that stopped the run, else null).
`waiting_for_esp` is read live by the HTTP thread, since the loop thread publishes nothing while it waits for the ESP.

### 7.4 Data model (files; no database)

| File | Content | Producer -> consumer |
|---|---|---|
| `configs/*.config.json` | contract `SimulationConfig` (K§4-K§7), unchanged | user -> all |
| `configs/traffic/*.json` | `{"profile": "...", "duration_s": number, "num_requests": int}` (D19) | user -> generator |
| `requests.csv` | `request_id,time_s,src,dst` (K§11) | generator -> simulator |
| `results/output.csv` | `request_id,time_s,src,dst,elevator_id,event,floor` (K§12, D24) | simulator -> metrics, GUI |
| `results/metrics.json` | `RunMetrics.to_dict()` + allocator stats + state message count | `run` |
| `results/messages.jsonl` | `{"type":"config","method":M,"config":{...}}`, then `{"type":"state","state":{...}}` and `{"type":"request","request":{...},"committed":"E1","decision":DECISION}` in call order | `RecordingAllocator` -> `SequenceReplayer` |
| `results/compare.csv`, `summary.json`, `summary.md` | one row per run; means per cell; paired differences | `compare` -> `results.md`, GUI chart |

Entities in memory: `BuildingConfig` 1-* `ElevatorSpec`; `SimulationEngine` 1-* `SimCar`, 1-* `Passenger`;
a `Passenger` has 1..n request IDs (retries) and at most one car at a time; `FleetModel` 1-* `CarModel`, each
holding riders/waiting `PlanPassenger`s by request ID.

---

## 8. Principles and patterns (each with its present reason)

| Principle / pattern | Where | Why here |
|---|---|---|
| Single responsibility | one class per rule: `MotionTable` (physics), `AnchorResolver` (where), `StopPlanner` (order), `TimelineEstimator` (when), `CarModel` (belief), `FleetModel` (routing), allocators (choice) | each rule of the annexes is unit-tested alone and ported 1:1 to C++ |
| Dependency inversion | `SimulationEngine` depends only on `Allocator` | local, recording and ESP allocators are swapped without touching the engine (D10) |
| Open/closed + **Template Method** | `FleetAllocator._pick` in 3 subclasses | the 3 methods share filter, model and cost display and differ only in the pick rule (D17, D22) |
| Liskov | `EspAllocator`, `RecordingAllocator` usable wherever an `Allocator` is expected | `run --esp` and `serve --esp` reuse the same engine |
| Interface segregation | `Allocator` has 5 methods; `CoreDriver` 5 | each client needs all of them, nothing more |
| **Decorator** | `RecordingAllocator` | records sequences for the equivalence test without changing allocators |
| **Proxy with fallback** | `EspAllocator` (remote proxy + local copy) | D10 parallel check and instant takeover |
| Composition over inheritance | `SimCar` and `CarModel` *use* the same `AnchorResolver`/`StopPlanner`/`MotionTable` instead of sharing a base class | physical car and believed car have different states; they share rules, not data |
| Value objects (immutable) | domain messages, `Plan`, `CarEvaluation`, `Decision` | safe sharing between threads (GUI) and trivial equality in tests |
| **Active object** | `LiveSession` | only one thread touches the engine; GUI stays responsive while the ESP is slow (D10) |
| Effects as return values | `SimCar` returns `Effect`s | `SimCar` is testable without an engine; one place (engine) orders side effects (D23) |
| Factory function | `make_allocator`, `makeAllocator` | method name from CLI / `/config?method=` |
| Encapsulation | `CarModel` state changes only through `assign` / `apply_state` | the plan is always recomputed, never patched (D7) |
| No speculative abstraction | no plugin system, no DI container, no repository layer, no abstract `Car` base, no event bus | none has a present use |

---

## 9. Reuse plan

| Need | Reused | Instead of |
|---|---|---|
| JSON, CSV, HTTP server/client, threads, random, statistics, heap, CLI, subprocess | Python standard library: `json`, `csv`, `http.server.ThreadingHTTPServer`, `urllib.request`, `threading`, `queue`, `random`, `math`, `statistics`, `heapq`, `argparse`, `subprocess`, `dataclasses`, `enum` | FastAPI, requests, numpy, jsonschema (D26: nothing to install) |
| Test runner | stdlib `unittest` (`python -m unittest discover -s tests -t .`); pytest can also run these tests if installed | hand-made runner; requiring pytest |
| JSON in C++ (PC and ESP) | **ArduinoJson v7.4.3** (MIT): one single header vendored in `cpp/third_party/`, used by clang++ and by `arduino-cli` (`--library cpp/third_party`); no library manager | writing a parser; two different parsers |
| WiFi and HTTP on the board | Arduino-ESP32 core: `WiFi.h` (`softAP`), `WebServer.h` | ESP-IDF HTTP server (more code, D28) |
| Build | `arduino-cli` / Arduino IDE; `clang++` from Xcode command-line tools | CMake, PlatformIO |
| Diagrams | Mermaid, rendered by GitHub | image files |
| Charts and animation | plain SVG in `app.js` | chart libraries or CDN (D27, offline) |
| Contract reference | `docs/contract/elevator-contract.schema.json` and `example.config.json` as test data | a JSON Schema library (D26) |

---

## 10. Performance and resources (only where asked)

- **ESP round trip** (D10: < 500 ms target): per request, cost `O(cars x (passengers + stops))` with at most a few
  dozen passengers per car: well under 10 ms on an ESP32; HTTP dominates. The firmware logs compute time
  (`micros()`) and the PC measures round trip (`rtt_ms_mean`, `rtt_ms_max`, reported in `results.md`).
- **ESP memory**: limits [C9] (span <= 200 floors, <= 16 cars) bound motion tables to 2 x 201 x 8 bytes per car;
  the idempotency map grows by one short entry per request (a few KB for a demo run). JSON documents are freed after each request.
- **`compare`**: 480 runs of <= 150 passengers; expected to take minutes at most in pure Python. Parallel runs
  (`multiprocessing`) are not planned unless measured time exceeds 10 minutes.
- **GUI**: snapshot published at about 20 Hz, browser polls at 5 Hz (D13).

---

## 11. Error handling summary (D25)

| Source | Detection | Reaction |
|---|---|---|
| Config, traffic, requests files | `ConfigValidator`, `load_traffic`, `RequestsCsvReader` | whole file rejected before the run, every issue listed, exit code 2 |
| GUI entry | `LiveSession.submit` | HTTP 400 with message; run continues |
| Message to ESP / fake ESP | `JsonCodec` + `Controller` | HTTP 400 (409 when not configured) |
| ESP answer missing, late or invalid | `HttpEspLink`, `MessageValidator.response` | logged; `pc_fallback` until the end of the run; banner |
| Local invariant broken | `SimCar`, `SimulationEngine`, `StopPlanner` | `SimulationError` / `PlanningError`, exit code 1 (a bug, never hidden) |
| Missing C++ compiler | `CppBuilder` | C++ tests skipped with a visible reason (D29); `fake-esp` exits with a message |

---

## 12. Implementation tasks (ordered, small)

Rules for every task: Python standard library only (tests use stdlib `unittest`, so nothing to install); English code and comments; type hints on
every public function; `python -m unittest discover -s tests -t .` green before handing over; no task modifies `docs/contract/`.
Order: Python simulator and experiments (T1-T13), GUI (T14-T15), C++ port + fake ESP + equivalence + ESP client (T16-T19), firmware and board (T20-T21).

| Task | Goal | Files | Interface delivered | Done when (acceptance tests) | R / D |
|---|---|---|---|---|---|
| **T1** Runnable skeleton | package, CLI with 5 subcommands that print "not implemented" and exit 2, test setup | `elevator/__init__.py`, `__main__.py`, `cli.py`, `errors.py`, `pyproject.toml`, `tests/__init__.py`, `tests/integration/test_cli.py`, `configs/example.config.json` (byte copy of the contract example), `results/.gitkeep` | `main(argv: list[str] \| None = None) -> int` | `python -m elevator --help` exits 0 and lists `generate run compare serve fake-esp`; each `<cmd> --help` exits 0; `configs/example.config.json` equals `docs/contract/example.config.json` | R6, D26, D32 |
| **T2** Domain + time | value objects and conversions | `timeutil.py`, `domain/config.py`, `domain/messages.py`, `tests/unit/test_domain.py` | 5.1 | `to_ms(3.10) == 3100`, `to_ms(0.8) == 800`, `format_ms(22217) == "22.217"`, `format_ms(5) == "0.005"`; `FloorSet` from range and list; capacity 13 and 20 for the example (D18); wire round trip of the 3 messages; `to_wire` of `ElevatorState` omits `None` fields | R33-R35, R49, R53, R55, D16, D18 |
| **T3** Strict JSON + config validation | `loads_strict`, `ConfigValidator`, `load_config` | `files/strict_json.py`, `files/config_validator.py`, `tests/unit/test_config_validation.py` | 5.2 | example config valid; one failing test per rule: extra key at each level, missing required key, wrong type, `true` as number, NaN, duplicate key, empty floor list, duplicate floor, each K§13.1-5 and 7, speed 0.0004, capacity 0 (`max_weight_kg` 50), span 201; a file with 3 errors reports 3 issues with paths | R36-R43, R64-R68, R70, D16, D18, D25, [C9] |
| **T4** CSV + traffic + message log files | readers/writers | `files/requests_csv.py`, `files/output_csv.py`, `files/traffic.py`, `files/message_validator.py`, `files/message_log.py`, tests | 5.2 | contract example CSV read; wrong header, `src == dst`, unservable trip (E2-only floors), unsorted times, duplicate ID, `-retry1` ID, `nan` time each rejected with row number; ties in any order accepted; writer output byte-exact (`R1,3.100,0,7`); traffic defaults and bad keys; `MessageValidator.response` rejects unknown car and car not serving `dst` | R15, R21, R57-R62, R69, R71, D19, D24, D25 |
| **T5** Generator + `generate` command | 2.13 | `gen/generator.py`, `cli.py`, `tests/unit/test_generator.py` | 5.3 | same seed -> identical file, other seed -> different; N rows; strictly increasing times; IDs `R1..RN`; every trip servable; with N = 10000 shares within ±2 % of D19 for each profile; `python -m elevator generate --config configs/example.config.json --out /tmp/x.csv` exits 0 | R15, R16, R40, R59, D19 |
| **T6** Motion table | 2.2 | `core/motion.py`, `tests/unit/test_motion.py` | 5.4 | values of 2.2 (11417, 17667, 11333, 13000); triangular case (`k < v²/a`) checked by hand for E1 k = 1, 2; tables non-decreasing; `brake <= travel` | R44, D16 |
| **T7** Anchor + stop planner | 2.3, 2.4 | `core/planner.py`, `tests/unit/test_planner.py` | 5.4 | the 4 cases of annex A's table; forced stop case (moving, braking begun, -d passenger at target: target first); arrived case (resolved as stopped); skip-floor car: `p` skips unserved floors; stopped car with a -d passenger at `f`: `f` first [C1]; d fallback rules [C4]; property test on 500 random inputs (seeded): every `src` before its `dst`, every passenger served, no two equal consecutive floors | R27, R28, R51, D7, [C1], [C2], [C4] |
| **T8** Timeline + car model | 2.5-2.7 | `core/timeline.py`, `core/car_model.py`, `tests/unit/test_car_model.py` | 5.4 | golden: R1 on E1 cost 19117, arrival 22217; R2 costs 52851 (E1) and 31133 (E2) with queues of 2.15; annex B transitions: doors open (exchange, refused forgotten), departure (board-or-forget [C5], `persons` mismatch counted), idle; duplicate state ignored; board-now while `now < exchange_end`; reopen after; `evaluate` leaves the model unchanged (snapshot equal before/after) | R4, R52, R56, D3, D15, D21, [C3], [C5] |
| **T9** Fleet + allocators + recording | 2.7, 2.8 | `core/fleet.py`, `core/allocators.py`, `core/recording.py`, `tests/unit/test_allocators.py` | 5.4 | capacity filter excludes a full plan; overflow flag when all are full; ties -> config order; round robin cycles over allowed cars and follows commits of another car; nearest uses `p` of a moving car; `choose` twice gives the same decision; `RecordingAllocator` writes the 3 line types | R2, R3, R12, D10, D17, D22 |
| **T10** Passenger, sampler, events, effects | building blocks of the simulator | `sim/passenger.py`, `sim/boarding.py`, `sim/events.py`, `sim/effects.py`, tests | 5.5 | `EventQueue` order of 2.10 (car < retry < request at equal time; cars by index; FIFO otherwise); sampler deterministic per seed, `boarding_ms >= min_ms`; retry IDs `R5-retry1`, `R5-retry2` | R40, R47, D8, D20, D23 |
| **T11** `SimCar` | 2.9 | `sim/car.py`, `tests/unit/test_sim_car.py` | 5.5 | golden stop times of R1 (5100, 22217, std = 0); board-now during `OPEN` (PICKUP = request time); reopen during `CLOSING` (+ full `door_open_ms`); full car: no reopen, refused -> `RetryNeeded` at `CLOSED`; retarget while moving to a nearer floor before braking, not after; `hold_door` adds 5 s; state messages exactly as annex B; stale epoch ignored | R44-R48, R50, D9, D15, D21 |
| **T12** Engine, metrics, `run` command | 2.10-2.14 | `sim/engine.py`, `sim/metrics.py`, `cli.py`, `tests/integration/test_golden.py`, `test_invariants.py`, `test_overflow.py` | 5.5 | golden 2.15 rows in `output.csv` byte-exact; invariants on 5 seeds x 3 methods x 2 profiles: everybody delivered, `persons <= capacity`, wait >= 0, ride > 0, rows sorted, 3 rows per non-abandoned ID, 1 ASSIGN row per abandoned ID, PICKUP floor = src, DROPOFF floor = dst; `tiny_capacity.config.json` scenario produces `-retry1` and correct totals from first ASSIGN; queue and persons mismatches = 0 when every `std` is 0; same seed -> identical output; `run` writes `output.csv`, `metrics.json`, `--log` file | R17, R18, R21, R22, R54, R60-R63, D8, D12, D23, D24, D30 |
| **T13** Experiments, `compare` command | D12 | `experiments/compare.py`, `configs/traffic/*.json` (8 files), `cli.py`, tests | 5.6 | `PairedComparison` on a hand example (diffs 1, 2, 3: mean 2, CI 2 ± 4.303 x 1 / sqrt(3)); `compare --seeds 2` runs 3 x 4 x 2 x 2 = 48 runs and writes the 3 files; same requests for every method of a seed | R18, R26, D12 |
| **T14** GUI back end, `serve` command | `LiveSession`, `GuiServer`, API | `gui/session.py`, `gui/server.py`, `cli.py`, `tests/integration/test_gui_api.py` | 5.8, 7.3 | on an ephemeral port: `/api/state` has every key of 7.3; valid request -> 200 + ID, then the passenger appears in `waiting` within 2 s at speed 20; `src == dst` -> 400; speed change; hold door; `/api/results` 404 without file; server bound to 127.0.0.1 | R19, R29-R31, D9, D13, D27 |
| **T15** Web front end | animated building and panels | `web/index.html`, `web/app.js`, `web/style.css`, `tests/integration/test_web_static.py` | 5.8 | static test: files served; ids `building`, `decision`, `request-form`, `speed`, `banner`, `chart`, `sensors` present; no `http://` or `https://` URL in the files (offline). Manual checklist in the test docstring: cars move smoothly, costs shown, banner turns orange on fallback | R19, D4, D13, D27 |
| **T16** C++ skeleton: types, motion, planner, `alloc_cli` (`tables`, `plan`, `quit`), `CppBuilder`, `CppCoreProcess` | first C++ build | `cpp/ElevatorCore/library.properties`, `src/types.h`, `motion.*`, `stop_planner.*`, `json_codec.*` (config parsing only), `ElevatorCore.h`, `cpp/tools/alloc_cli.cpp`, `cpp/third_party/ArduinoJson.h` + licence, `remote/cpp_process.py`, `tests/equivalence/test_cpp_tables.py`, `test_cpp_planner.py` | 5.9, 7.1 | builds with the command of section 3 without warnings; tables equal to Python for the 3 configs; `plan` equal to Python on the annex A cases and on 500 seeded random inputs; tests skipped with a clear reason when no compiler | D1, D16, D28, D29 |
| **T17** C++ model, allocators, controller, full codec | rest of the algorithm in C++ | `timeline.*`, `car_model.*`, `fleet_model.*`, `allocators.*`, `controller.*`, `json_codec.*` (all messages, all validation rules), `alloc_cli.cpp` (`config state choose commit snapshot`), `remote/replay.py`, `tests/equivalence/test_cpp_sequences.py` | 5.7, 5.9, 7.1 | sequences recorded with `RecordingAllocator` (example + skip-floor + tiny-capacity configs; 4 profiles; 3 methods; 3 seeds; one run with `hold_door`) replay with **zero** difference in tables, decisions (car, overflow, all costs, distances, arrivals, queues) and snapshots; C++ config validation rejects the same invalid files as T3 (shared fixture list) | R23, D1, D16, D17, D25, D30 |
| **T18** HTTP router + fake ESP + `fake-esp` command | ESP API on the PC | `http_router.*`, `alloc_cli.cpp` (`http`), `remote/fake_esp.py`, `cli.py`, `tests/link/test_fake_esp_http.py` | 5.7, 7.2 | each row of 7.2 tested over real HTTP: config 200/400, request 200 with exact `Response` keys, duplicate request same answer and `duplicates` = 1, same ID other body 400, 409 before config, state duplicate, status counters, 404/405 | R24, R25, R39, D10, D11, D25, D29 |
| **T19** ESP client + `--esp` | `HttpEspLink`, `EspAllocator`, wiring in `run` and `serve`, banner data | `remote/esp_link.py`, `remote/esp_allocator.py`, `cli.py`, `gui/session.py`, `tests/link/test_esp_allocator.py` | 5.7 | with the fake ESP: `run --esp` output identical to the local run and 0 mismatches; fake ESP configured with another method (test hook): ESP choices followed, mismatches counted; `--delay-ms 1500`: fallback after 1 s + retry, run completes, `mode == pc_fallback`; `--stop-after 3`: fallback at request 4; RTT stats present | R23-R25, D10, D11, D14 |
| **T20** Firmware sketch | ESP32 application | `firmware/elevator_esp32/elevator_esp32.ino`, `secrets.example.h`, `firmware/README.md` (flash steps, `arduino-cli` command of section 3, how to join the AP) | 5.9 | review: sketch contains only WiFi/WebServer glue and calls `HttpRouter::route`; `secrets.h` is ignored by git; no compilation is required before the board is available. When the board arrives: compiles with `arduino-cli`, `curl` on each route of 7.2 behaves like the fake ESP. As built (21/12/2026): compiles without warning for `esp32:esp32:esp32c6:CDCOnBoot=cdc` (90 % of flash); optional check `FIRMWARE_BUILD=1 python3 -m unittest tests.link.test_firmware_build` | R23-R25, D2, D11, D28, D33 |
| **T21** Board tests | run on the real board and RTT | `BoardDriver` in `elevator/remote/replay.py`; `tests/link/test_board_replay.py` (3 tests, skipped unless `ESP_ADDR` is set; the unplug test also needs `ESP_UNPLUG_TEST=1`); scripted real-board run recorded in `results/board_test/` (`docs/results.md` §6) | 5.7 | recorded sequences replayed on `PythonCoreDriver` and `BoardDriver` with zero decision difference, and `run --esp` writes an `output.csv` identical to the local run with 0 mismatches (both passed against the fake ESP, not yet run against the board); real board, scripted run of 21/12/2026: 50 requests, every decision from the board, 0 mismatch with the parallel PC copy (live equivalence, D10), `output.csv` byte-identical to the PC-only run, RTT reported. Fallback covered by the fake-ESP link tests (T19) and the manual unplug test | R23-R25, D10, D14, D30 |

Documentation tasks (`problem.md`, `allocation.md`, `parameters.md`, `testing.md`, `results.md`, `README.md`, D31)
are done by the documentation writer from this design and are not listed here.

---

## 13. Clarifications made by this design (to validate)

These refine the annexes where they leave freedom; none changes a validated decision's intent.
Status: C1-C9 VALIDATED by the student on 20/12/2026.

| Id | Clarification | Why | Affects |
|---|---|---|---|
| C1 | When the car is stopped or forced to stop at `p`, every waiting passenger at `p` boards at `p` in pass 1, whatever their direction | Annex A's literal pass 1 would send the car away and back for a -d passenger at its current floor, contradicting D7 ("at a stop everyone boards"), D21 (reopen) and annex C (reopen). Annex A's four examples are unchanged | planner, both languages |
| C2 | Moving car: if braking toward the target has begun, `p = target` and it is a forced stop (C1 applies); if arrival time has passed, the car is treated as stopped at the target | Annex A says "the target is fixed" but its literal pass 1 could put another floor first while the car must stop at the target | anchor, both languages |
| C3 | The algorithm model applies annex B's deterministic rules itself at commit: idle -> opening or moving; doors closing -> reopening (phases `OPENING`, `AT_FLOOR`) | Otherwise, between the commit and the next state message, estimates would ignore a doors opening already in progress | `CarModel` |
| C4 | `d` of a stopped car without reference floor and without newcomer is +1; the reference queue is the caller's last plan | Annex A does not cover a replan without newcomer; the value never changes the result when nobody remains | anchor |
| C5 | On a departure (or idle) message from `f`, waiting passengers of the model at `f` board in assignment order while capacity allows; the others are forgotten | Covers passengers assigned while doors were open or closing (no extra doors-open message); same rule as the simulator, so the models stay in sync | `CarModel.apply_state` |
| C6 | A reopen produces a second "doors fully open" message for the same stop | D15 says "exactly two moments per stop"; a reopen is a new opening of the doors | simulator, model |
| C7 | A fifth CLI command `fake-esp` | D32 lists four commands; the fake ESP is a separate process (D29) | CLI |
| C8 | Default traffic (no `traffic.json`): `up_peak`, 600 s, 50 requests; experiment loads light = 40, heavy = 150 requests per 600 s | D19 says "defaults exist" and D12 says loads are fixed before looking at the ranking, without values | generator, compare |
| C9 | Implementation limits: building span <= 200 floors, <= 16 elevators; ESP replies 409 when not configured; requests older than the last message rejected (400) | ESP memory; the contract sets no limit. 409 is not "invalid data" (D25) | validation, ESP |

Note on D15 ("queue received != queue planned ... zero in our own tests"): this holds when every `std` is 0.
With random boarding times the model's estimated end of boarding can differ from the real one, so a newcomer may
board in the simulator while the model expects a reopen (or the reverse); C5 resynchronizes the model at the next
message, but a few transient mismatches can be counted. They are reported, not hidden.

