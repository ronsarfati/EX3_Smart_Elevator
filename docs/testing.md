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
  a board: it is automated when `ESP_ADDR` is set (skipped otherwise) and can target the fake ESP too; the real
  ESP32 run of 21/12/2026 is recorded in `results/board_test/`.
- **Nothing to install**: tests use the standard library `unittest` (D26).

## 2. Layers

```mermaid
flowchart LR
  U["1. Unit<br/>one rule per class"] --> G["2. Golden<br/>contract example, exact times"]
  G --> I["3. Invariants<br/>random runs"]
  I --> E["4. Python / C++ equivalence<br/>recorded message sequences"]
  E --> L["5. Link<br/>fake ESP over HTTP, fallback"]
  L --> F["6. Firmware build<br/>optional, arduino-cli"]
  F --> B["7. Board<br/>ESP32-C6 or fake ESP, ESP_ADDR"]
```

| # | Layer | What it proves | Where | Needs |
|---|---|---|---|---|
| 1 | **Unit** | each rule is correct alone: validation, motion table, anchor and stop planner, timeline, car model, cost, capacity filter, the three pick rules, events, boarding draws, generator, metrics | `tests/unit/` | Python |
| 2 | **Golden** | the whole chain reproduces values computed by hand on the contract's own example (below) | `tests/integration/test_golden.py` | Python |
| 3 | **Invariants** | on many generated runs, properties that must always hold | `tests/integration/test_invariants.py`, `test_overflow.py` | Python |
| 4 | **Equivalence** | the C++ code gives identical tables, plans, decisions and car models as Python, on recorded and random sequences; the C++ JSON codec accepts and rejects the same inputs; no memory error under sanitizers | `tests/equivalence/` | C++ compiler |
| 5 | **Link** | the HTTP protocol, idempotency, error codes, the ESP client and the PC fallback | `tests/link/test_fake_esp_http.py`, `test_esp_allocator.py` | C++ compiler |
| 6 | **Firmware build** | the sketch compiles for the ESP32-C6 and fits in flash; a missing `secrets.h` fails with a clear message; `secrets.h` is ignored by git | `tests/link/test_firmware_build.py` | `arduino-cli` + `esp32:esp32` core, `FIRMWARE_BUILD=1` (the git checks always run) |
| 7 | **Board** | the board takes every decision identical to the Python core (recorded sequences and a `run --esp`); round-trip time is measured; fallback when unplugged (manual) | `tests/link/test_board_replay.py` (`BoardDriver`); scripted real-board run recorded in `results/board_test/` ([`results.md`](results.md) §6) | `ESP_ADDR` set (board flashed and laptop on its WiFi, or the fake ESP); `ESP_UNPLUG_TEST=1` for the unplug test |

Layers 4 and 5 are **skipped with a visible reason** if no C++ compiler is found (D29); the two compile tests of
layer 6 are skipped unless `FIRMWARE_BUILD=1`. The three tests of layer 7 are skipped unless `ESP_ADDR` is set;
the unplug test also needs `ESP_UNPLUG_TEST=1` and a person unplugging the board (design §12 T21).

Test count (last full run, 21/12/2026, `python3 -m unittest discover -s tests -t . -v`): **572 tests** (unit 403,
integration 64, equivalence 59, link 46), `OK (skipped=5)`: the two firmware compilations and the three board
tests.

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
the first `ASSIGN` (D8, D17). D8 refinement: a saturated building never stops the run. Tests check that a heavy
load on the tiny building completes and reports `retries`, `max_retries_per_passenger` and
`passengers_with_retries` (`test_run_extra.py`), that more than 50 refusals of one passenger still complete
(`test_sim_extra.py`), and that only the bug guard (`RETRY_BUG_GUARD`, 10 000) raises (`test_sim_blocks.py`).

### 2.3 Equivalence (layer 4, D1)

`RecordingAllocator` records every message of a Python run (`results/messages.jsonl`: configuration, state
reports, requests with the committed car). `SequenceReplayer` replays the file on Python and on the C++
executable `alloc_cli`, and compares after **each** line (design §6.4, §7.1):
- motion tables of every car;
- each decision: chosen car, `overflow`, and for every car `cost_ms`, `distance`, `arrival_ms`, `queue`;
- the snapshot of every car model.

It stops at the first difference and reports the line, the field and both values.

| Test file | Content |
|---|---|
| `test_cpp_sequences.py` | 180 recorded runs: example and skip-floor configurations × 8 traffic files, tiny capacity × 4 light files, × 3 methods × seeds 101, 202, 303; asserts more than 10 000 decisions and 10 000 state messages, with overflow decisions and retries present (counted: 22 541 decisions, 38 511 state messages, [`results.md`](results.md) §5); plus 6 runs with the "door blocked" button |
| `test_cpp_random_equivalence.py` | new random buildings and traffic (90 scenarios, 12 tall buildings up to the 200-floor limit, 15 with door holds); limits 200 floors / 16 cars accepted, 201 / 17 refused; `alloc_cli` rebuilt with `-fsanitize=address,undefined` replays sequences and hostile inputs without any report |
| `test_cpp_planner.py`, `test_cpp_tables.py` | stop planner alone on the annex A table and 500 seeded random inputs (T16); motion tables of the test configurations |
| `test_cpp_validation.py`, `test_cpp_extra.py` | the C++ configuration and message validation rejects the same invalid inputs as Python (shared fixtures); JSON edge cases (rounding to ms, BOM, NaN, duplicates, integers beyond 64 bits, deep nesting, Unicode); `alloc_cli` process errors and build behaviour |

### 2.4 Link (layer 5), firmware build (layer 6) and board (layer 7)

- Fake ESP (`python -m elevator fake-esp`): every route of the ESP API is tested over real HTTP (design §7.2):
  200/400/409 replies, exact `Response` keys, a repeated `request_id` answered identically and not committed
  twice, status counters, 404/405 (T18).
- ESP client (`--esp`): output identical to the local run with 0 mismatches; ESP choices followed and mismatches
  counted when the ESP uses another method; with a reply delay of 1.5 s, fallback after 1 s plus one retry and the
  run completes; after the fake ESP stops answering, fallback at the next request; round-trip statistics present
  (D10, T19).
- Firmware build (`FIRMWARE_BUILD=1`): `arduino-cli compile` of a temporary copy with `secrets.example.h`
  succeeds and fits in flash; without `secrets.h` the build fails with the expected `#error`.
- Board tests (`tests/link/test_board_replay.py`, T21), run when `ESP_ADDR` names a board or a fake ESP:
  - `BoardReplayTest`: 4 recorded sequences (the three methods, example and skip-floor buildings) replayed on
    `PythonCoreDriver` and `BoardDriver`; zero difference in any decision (car, `overflow`, every car's cost,
    distance, arrival, queue). `BoardDriver` uses `POST /config`, `/state`, `/request` and reads the full decision
    from `GET /status` (`last_decision`); the board cannot report its car models, so snapshots and tables are not
    compared, and it commits its own choice (a different choice shows up as a decision difference);
  - `BoardRunTest`: `run --esp` on 50 generated requests (`up_peak`, seed 42) writes an `output.csv` identical to
    the local run, with 0 mismatches; the round trip is printed;
  - `BoardUnplugTest` (manual, `ESP_UNPLUG_TEST=1`): unplugging the board during a 300-request run leads to the PC
    fallback and the run completes.

  These tests were run against the fake ESP (`ESP_ADDR=127.0.0.1:<port>`): 2 passed, unplug test skipped. They
  have not been run against the real board.
- Real board (scripted run, 21/12/2026): `run --esp 192.168.4.1` on 50 requests: 50 answers from the board,
  0 mismatch with the parallel PC copy (live equivalence, D10), `output.csv` byte-identical (`cmp`) to the PC-only
  run, mean round trip 20.4 ms, max 110.3 ms; `/status` reports 0 errors. Evidence in `results/board_test/`,
  procedure and figures in [`results.md`](results.md) §6. The fallback was verified with the fake ESP (above), not
  by unplugging the board.

### 2.5 GUI

Automated: API keys, request form validation, speed control, door-blocked button, server bound to `127.0.0.1`
(`tests/integration/test_gui_api.py`); static files served, required element IDs present, no external URL in
`web/` (offline, D27; `test_web_static.py`). Manual checklist (in that test's docstring): cars move smoothly,
each car's cost is shown, the banner turns orange on fallback.

## 3. Test data

| Data | Use |
|---|---|
| `configs/example.config.json` (byte copy of the contract example) | golden, invariants, equivalence |
| skip-floor building, built in code (`skip_floors_raw()` in `tests/equivalence/cpp_support.py`) | cars skipping floors (R37, R71) |
| `configs/tiny_capacity.config.json` | full cars, retries, overflow (D8, D17) |
| `configs/traffic/{up_peak,down_peak,lunch,interfloor}_{light,heavy}.json` | generated traffic (D19) |
| invalid fixture files, one per validation rule | validation in Python and C++ (D25) |
| message sequences recorded on the fly with `RecordingAllocator` (same format as `run --log`) | equivalence |
| `results/board_test/requests.csv` (50 requests, `up_peak`, seed 42) | real-board run |

## 4. Traceability (requirements → tests)

| Requirements | Tested by |
|---|---|
| R2, R3, R12, R56 (one final car per call, online) | unit: allocators (`choose` has no side effect, `commit` final); invariants |
| R4, R18, R63 (total time) | golden; unit: cost; metrics tests; experiments (`results.md`) |
| R15, R16, R57-R59 (request list, generator) | unit: generator (same seed → same file, shares within ±2 % for N = 10000, servable trips, IDs); CSV reader/writer |
| R17 (complete simulation) | golden; invariants |
| R19 (GUI) | GUI API and static tests; manual checklist |
| R21, R22, R60-R62 (output format, stops) | golden (byte-exact); invariants (row order, floors, 3 rows) |
| R23-R25 (allocation on the ESP, link) | equivalence; link; firmware build; board tests (`test_board_replay.py`, `ESP_ADDR`); real-board run (`results/board_test/`) |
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
python3 -m unittest discover -s tests -t .                              # all layers available on this machine (about 2 min)
python3 -m unittest discover -s tests/unit -t .                         # one layer
FIRMWARE_BUILD=1 python3 -m unittest tests.link.test_firmware_build -v  # firmware compilation (about 30 s, warm cache)
python3 -m pytest -q                                                    # same tests, if pytest is installed
```
Board tests (laptop joined to the board's access point; with the fake ESP use `ESP_ADDR=127.0.0.1:8080`):
```
ESP_ADDR=192.168.4.1 python3 -m unittest tests.link.test_board_replay -v
ESP_ADDR=192.168.4.1 ESP_UNPLUG_TEST=1 python3 -m unittest tests.link.test_board_replay.BoardUnplugTest -v   # manual: unplug during the run
```
Scripted real-board run: commands of [`results.md`](results.md) §6.

C++ tests build `build/alloc_cli` automatically when a compiler (`$CXX`, `clang++`, `c++` or `g++`) is found
(design §5.7, `CppBuilder`).
