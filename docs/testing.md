# Testing strategy (To Do 9)

This document defines how the system is tested (TD9, R20). It follows D30 and the acceptance tests of each
implementation task in [`design.md`](design.md) §12. `R<n>`: [`requirements.md`](requirements.md); `D<n>`:
[`decisions.md`](decisions.md).

## 1. Principles

- **Two implementations, one specification**: the allocation algorithm exists in Python (simulator) and in C++
  (ESP32). Every rule is specified with integer milliseconds (D16), so the two must agree **exactly**, not within
  a tolerance (D1).
- **Compare more than the chosen car**: equivalence tests compare costs, distances, arrival estimates, planned
  queues and the full car models, because identical choices can hide different internals (D1).
- **Deterministic runs**: the simulated clock never reads real time (D10, D23) and all random values come from
  the seed (R40, D20), so every test is repeatable.
- **Tests run without the board**: the fake ESP runs the real C++ code on the PC (D29). Only the last layer needs
  the ESP32.
- **Nothing to install**: tests use the standard library `unittest` (D26).

## 2. Layers

```mermaid
flowchart LR
  U["1. Unit<br/>one rule per class"] --> G["2. Golden<br/>contract example, exact times"]
  G --> I["3. Invariants<br/>random runs"]
  I --> E["4. Python / C++ equivalence<br/>recorded message sequences"]
  E --> L["5. Link<br/>fake ESP over HTTP"]
  L --> B["6. Board<br/>real ESP32"]
```

| # | Layer | What it proves | Where | Needs |
|---|---|---|---|---|
| 1 | **Unit** | each rule is correct alone: validation, motion table, anchor and stop planner, timeline, car model, cost, capacity filter, the three pick rules, events, boarding draws, generator, metrics | `tests/unit/` | Python |
| 2 | **Golden** | the whole chain reproduces values computed by hand on the contract's own example (below) | `tests/integration/test_golden.py` | Python |
| 3 | **Invariants** | on many generated runs, properties that must always hold | `tests/integration/test_invariants.py`, `test_overflow.py` | Python |
| 4 | **Equivalence** | the C++ code gives identical tables, plans, decisions and car models as Python | `tests/equivalence/` | C++ compiler |
| 5 | **Link** | the HTTP protocol, idempotency, error codes, the ESP client and the PC fallback | `tests/link/test_fake_esp_http.py`, `test_esp_allocator.py` | C++ compiler |
| 6 | **Board** | the same recorded sequences give the same decisions on the real ESP32; round-trip time is measured | `tests/link/test_board_replay.py` | ESP32, `ESP_ADDR` set |

Layers 4 and 5 are **skipped with a visible reason** if no C++ compiler is found; layer 6 is skipped unless
`ESP_ADDR` is set (D29, design §12 T21).

### 2.1 Golden values (D30, design §2.15)

Contract example configuration, boarding `std = 0`, requests `R1,3.10,0,7` and `R2,9.85,0,12`:

| Check | Expected |
|---|---|
| Motion table | E1 `travel_ms[7] = 11417`, `[12] = 17667`; E2 `[10] = 11333`, `[12] = 13000` |
| R1 | only E1 eligible, cost 19117 ms; `ASSIGN 3.100`, `PICKUP 5.100`, `DROPOFF 22.217` |
| R2 | E1 cost 52851 ms, queue `[7, 0, 12]`; E2 cost 31133 ms, queue `[0, 12]`; cost method picks E2 |
| R2 rows | `ASSIGN 9.850`, `PICKUP 22.983`, `DROPOFF 40.983` |
| `output.csv` | byte-exact (header, 3 decimals, order of D24) |

The R1 values match the contract's own example output (5.10 and 22.22, K§12); the derivation is in
[`allocation.md`](allocation.md) §8.

### 2.2 Invariants (layer 3)

Run on several seeds × the three methods × several traffic profiles (design §12 T12):
- every passenger is delivered; the run ends;
- persons in a car never exceed its capacity (R48);
- wait ≥ 0 and ride > 0 (R63);
- rows sorted by time; `PICKUP` floor = `src`, `DROPOFF` floor = `dst` (R62);
- three rows per request, except abandoned IDs, which have exactly one `ASSIGN` row (D8);
- same seed → identical output (R40);
- with every `std = 0`, the allocator's model matches the simulator: `queue_mismatches = 0` and
  `persons_mismatches = 0` (D15, design §13 note).

`tiny_capacity.config.json` forces full cars: the test checks the `-retry1` IDs and that totals are counted from
the first `ASSIGN` (D8, D17).

### 2.3 Equivalence (layer 4, D1)

`RecordingAllocator` records every message of a Python run (`results/messages.jsonl`: configuration, state
reports, requests with the committed car). `SequenceReplayer` replays the file on Python and on the C++
executable `alloc_cli`, and compares after **each** line (design §6.4, §7.1):
- motion tables of every car;
- each decision: chosen car, `overflow`, and for every car `cost_ms`, `distance`, `arrival_ms`, `queue`;
- the snapshot of every car model.

It stops at the first difference and reports the line, the field and both values. Sequences cover the example,
skip-floor and tiny-capacity configurations, the four profiles, the three methods, several seeds and one run with
the "door blocked" button (design §12 T17). The stop planner is also compared alone on 500 seeded random inputs
(T16). The C++ configuration validation must reject the same invalid files as Python (shared fixture list).

### 2.4 Link (layer 5) and board (layer 6)

- Fake ESP (`python -m elevator fake-esp`): every route of the ESP API is tested over real HTTP (design §7.2):
  200/400/409 replies, exact `Response` keys, a repeated `request_id` answered identically and not committed
  twice, status counters, 404/405 (T18).
- ESP client (`--esp`): output identical to the local run with 0 mismatches; ESP choices followed and mismatches
  counted when the ESP uses another method; with a reply delay of 1.5 s, fallback after 1 s plus one retry and the
  run completes; after the fake ESP stops answering, fallback at the next request; round-trip statistics present
  (D10, T19).
- Board: the recorded sequences of layer 4 are replayed on the ESP32 with zero difference in decisions;
  `run --esp 192.168.4.1` completes with the mean round-trip time reported; unplugging the board triggers the
  fallback banner (T21).

### 2.5 GUI

Automated: API keys, request form validation, speed control, door-blocked button, server bound to `127.0.0.1`
(`tests/integration/test_gui_api.py`); static files served, required element IDs present, no external URL in
`web/` (offline, D27; `test_web_static.py`). Manual checklist (in that test's docstring): cars move smoothly,
each car's cost is shown, the banner turns orange on fallback.

## 3. Test data

| Data | Use |
|---|---|
| `configs/example.config.json` (byte copy of the contract example) | golden, invariants, equivalence |
| `configs/skip_floors.config.json` | cars skipping floors (R37, R71) |
| `configs/tiny_capacity.config.json` | full cars, retries, overflow (D8, D17) |
| `configs/traffic/{up_peak,down_peak,lunch,interfloor}_{light,heavy}.json` | generated traffic (D19) |
| invalid fixture files, one per validation rule | validation in Python and C++ (D25) |
| `results/messages.jsonl` sequences | equivalence and board replay |

## 4. Traceability (requirements → tests)

| Requirements | Tested by |
|---|---|
| R2, R3, R12, R56 (one final car per call, online) | unit: allocators (`choose` has no side effect, `commit` final); invariants |
| R4, R18, R63 (total time) | golden; unit: cost; metrics tests; experiments (`results.md`) |
| R15, R16, R57-R59 (request list, generator) | unit: generator (same seed → same file, shares within ±2 % for N = 10000, servable trips, IDs); CSV reader/writer |
| R17 (complete simulation) | golden; invariants |
| R19 (GUI) | GUI API and static tests; manual checklist |
| R21, R22, R60-R62 (output format, stops) | golden (byte-exact); invariants (row order, floors, 3 rows) |
| R23-R25 (allocation on the ESP, link) | equivalence; link; board |
| R27, R28 (destination dispatch, grouping) | unit: planner (annex A cases, property test); cost |
| R36-R43, R64-R71 (contract validation) | unit: one failing test per rule; C++ shared fixtures |
| R40 (seed) | unit: sampler, generator; invariants (same seed → same output) |
| R44-R47 (motion, doors, boarding) | unit: motion table, simulator car; golden |
| R48 (capacity) | invariants; overflow scenario |
| R49-R52 (state messages, model correction) | unit: car model transitions; invariants (0 mismatches with `std = 0`) |
| R54 (full car) | overflow scenario (D8) |

## 5. How to run

Tests are written with the standard library `unittest` (D26, no installation needed). They also run with
`pytest` if it is installed, since pytest collects `unittest` test cases.

```
python -m unittest discover -s tests -v          # all layers available on this machine
python -m unittest discover -s tests/unit        # one layer
python -m pytest -q                              # same tests, if pytest is installed
ESP_ADDR=192.168.4.1 python -m unittest discover -s tests/link   # board tests, laptop joined to the ESP's WiFi
```

C++ tests build `build/alloc_cli` automatically when a compiler (`$CXX`, `clang++`, `c++` or `g++`) is found
(design §5.7, `CppBuilder`).
