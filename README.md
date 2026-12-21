# Smart elevator system: end-to-end design

Course assignment Ex3, "Introduction to Software Engineering (OOP/OOD)": end-to-end design of a smart elevator
allocation system. Passengers enter their **destination floor** before boarding (destination dispatch); the
system assigns each call to one car, online, so as to minimize the mean **total time from the call to arrival
at the destination** (wait + ride). The project contains a Python event-driven simulator with a browser GUI,
an allocation method based on the least added total time compared with two baselines, and the same allocation
algorithm ported to C++ and running on an ESP32 that the simulator queries over WiFi.

## Status

**Complete: every To Do item (1-12) is implemented, documented and tested, including on a real ESP32 board.**

- Simulator, GUI, request generator and experiment: done; 480-run experiment in [`docs/results.md`](docs/results.md).
- C++ allocation core: identical to the Python one on every compared value (0 difference over 22 541 recorded
  decisions, [`docs/results.md`](docs/results.md) §5).
- ESP32: firmware flashed on a Waveshare ESP32-C6-Zero; in a 50-request run the board answered every request,
  with 0 mismatch against the PC and an `output.csv` byte-identical to the PC-only run; mean round trip 20.4 ms
  ([`docs/results.md`](docs/results.md) §6).
- Tests: 572 tests, all passing; 5 skipped by default (2 firmware builds unless `FIRMWARE_BUILD=1`, 3 board tests
  unless `ESP_ADDR` is set, see [Tests](#tests)).

## Main result

On the contract's example building (two cars), the `cost` method gave a shorter mean total time than both
baselines in all 16 paired comparisons (4 traffic profiles × 2 loads × 2 baselines, 20 seeds each), with 95 %
intervals that exclude zero. Example, morning up-peak, light load: 48.43 s (cost) vs 56.69 s (round robin) and
80.29 s (nearest car). Details, heavy-load saturation and limits: [`docs/results.md`](docs/results.md).

## Scope

- **In**: destination entry (GUI form acting as the keypad), grouping through the cost function, simulated
  sensors (position, speed, load, door phase), a "door blocked" button, three allocation methods, ESP32 link with
  automatic PC fallback, experiments on four traffic profiles (decisions D9, D12, D13).
- **Out** (documented only): vibration sensors, keycard and mobile app, traffic prediction or machine learning
  (D6, D9).

## Requirements

- Python 3.11 or later, **standard library only**, nothing to install (D26). Developed with Python 3.15.
- For the C++ tests and the fake ESP: a C++17 compiler (`clang++`, `c++` or `g++`, or `$CXX`). Without one, those
  tests are skipped with a visible reason (D29).
- For the board: `arduino-cli` with the `esp32:esp32` core (D28). ArduinoJson does **not** need the Library
  Manager: it is vendored in [`cpp/third_party/`](cpp/third_party/) (v7.4.3, MIT).

## Quick start

All commands run from the repository root (`python3` or `python`). The files they generate (`results/requests.csv`, `results/output.csv`, `results/metrics.json`) are ignored by git.

```
# 1. Generate a request list from the class configuration (traffic settings optional, D19)
python3 -m elevator generate --config configs/example.config.json --traffic configs/traffic/up_peak_light.json --out results/requests.csv

# 2. Simulate with one method (cost | round_robin | nearest); writes output.csv and metrics.json next to it
python3 -m elevator run --config configs/example.config.json --requests results/requests.csv --method cost --out results/output.csv

# 3. Compare the three methods (4 profiles x 2 loads x 20 seeds = 480 runs)
python3 -m elevator compare --config configs/example.config.json --traffic-dir configs/traffic --seeds 20 --out results/

# 4. GUI in the browser (offline), then open http://127.0.0.1:8000 (Ctrl+C to stop)
python3 -m elevator serve --config configs/example.config.json --requests results/requests.csv
```

**Output format (TD10).** `output.csv` follows the class contract: one row per passenger event (`ASSIGN`,
`PICKUP`, `DROPOFF`). Each stop of a car is identified by the triplet `(elevator_id, floor, time_s)`: all
`PICKUP`/`DROPOFF` rows sharing it belong to the same stop. For example, in
[`results/board_test/pc/output.csv`](results/board_test/pc/output.csv) these two rows are one stop of E1 at floor 0
where two passengers board:

```
R2,33.956,0,2,E1,PICKUP,0
R3,33.956,0,2,E1,PICKUP,0
```

`metrics.json` counts these triplets as `stops`. Details and a larger example:
[`docs/parameters.md`](docs/parameters.md) §4.

Useful options: `run --log results/messages.jsonl` records every allocator call (input of the equivalence
replay); `--seed N` replaces the configuration seed; `serve --port N`. The GUI's start panel also offers the
generated traffic scenarios of `configs/traffic/` and an empty building fed only by the request form.

### Without the board: fake ESP

The fake ESP serves the ESP's HTTP API on the PC with the **same C++ code** as the firmware (D29):

```
python3 -m elevator fake-esp                      # terminal 1: listens on 127.0.0.1:8080
python3 -m elevator run --config configs/example.config.json --requests results/requests.csv --esp 127.0.0.1:8080
python3 -m elevator serve --config configs/example.config.json --requests results/requests.csv --esp 127.0.0.1:8080
```

`fake-esp --delay-ms 1500` or `--stop-after 3` shows the automatic PC fallback (D10).

### With the board

Flash the firmware and join the board's own WiFi access point as described in
[`firmware/README.md`](firmware/README.md) (the laptop has no Internet while connected, D11), then:

```
curl http://192.168.4.1/status
python3 -m elevator run   --config configs/example.config.json --requests results/requests.csv --esp 192.168.4.1
python3 -m elevator serve --config configs/example.config.json --requests results/requests.csv --esp 192.168.4.1
```

`run --esp` prints the number of answers, mismatches with the PC copy and the round-trip times, and stores them
in `metrics.json`. If the board stops answering (1 s timeout plus one retry), the run continues on the PC and the
GUI shows a "PC fallback" banner (D10).

## ESP32

- Board used: **Waveshare ESP32-C6-Zero**; any ESP32 with WiFi works with its own FQBN (D28).
- Firmware: [`firmware/elevator_esp32/`](firmware/elevator_esp32/), WiFi glue only; the algorithm is the shared
  library [`cpp/ElevatorCore/`](cpp/ElevatorCore/).
- WiFi credentials: copy `firmware/elevator_esp32/secrets.example.h` to `secrets.h` (ignored by git, D33) and set
  the access point name and password.
- Build, upload, serial monitor, manual `curl` checks and troubleshooting: [`firmware/README.md`](firmware/README.md).
- Board tests (T21): `BoardDriver` (`elevator/remote/replay.py`) replays recorded message sequences on the board
  and compares every decision with the Python core; see [Tests](#tests).

## Tests

```
python3 -m unittest discover -s tests -t .                          # all layers available on this machine
FIRMWARE_BUILD=1 python3 -m unittest tests.link.test_firmware_build -v   # optional: compiles the firmware

# optional, laptop on the board's WiFi (or ESP_ADDR=127.0.0.1:8080 with the fake ESP)
ESP_ADDR=192.168.4.1 python3 -m unittest tests.link.test_board_replay -v
# manual fallback test: unplug the board while the run is going
ESP_ADDR=192.168.4.1 ESP_UNPLUG_TEST=1 python3 -m unittest tests.link.test_board_replay.BoardUnplugTest -v
```

Last full run (21/12/2026, Python 3.15.2, Apple clang 21): `Ran 572 tests`, `OK (skipped=5)` (unit 403,
integration 64, equivalence 59, link 46). The five skipped tests are the two firmware compilations (need
`FIRMWARE_BUILD=1` and `arduino-cli`) and the three board tests of `tests/link/test_board_replay.py` (need
`ESP_ADDR`; the unplug test also `ESP_UNPLUG_TEST=1`). The board tests have been run against the fake ESP
(2 passed, unplug test skipped); the real-board evidence is the scripted run recorded in
[`results/board_test/`](results/board_test/) (50/50 answers, 0 mismatches, [`docs/results.md`](docs/results.md) §6).
Layers: unit, golden values, invariants, Python/C++ equivalence (also under sanitizers), HTTP link and fallback,
GUI, firmware build, and the board. See [`docs/testing.md`](docs/testing.md).

## Assignment To Do list → files

| To Do | Item | Where |
|---|---|---|
| 1 | Repository | this repository |
| 2 | Optimization problem | [`docs/problem.md`](docs/problem.md) |
| 3 | High-level design (components, simulation and ESP32) | [`docs/design.md`](docs/design.md) §1 |
| 4 | Low-level design (classes, public methods and parameters) | [`docs/design.md`](docs/design.md) §2-§8 |
| 5 | Allocation method | [`docs/allocation.md`](docs/allocation.md) |
| 6 | Simulation parameters in JSON (class contract) | [`docs/parameters.md`](docs/parameters.md) §1, [`docs/contract/`](docs/contract/) |
| 7 | Time-based request list and generator | [`docs/parameters.md`](docs/parameters.md) §2-§3, [`elevator/gen/`](elevator/gen/) |
| 8 | Simulation and GUI | [`elevator/sim/`](elevator/sim/), [`elevator/gui/`](elevator/gui/), [`web/`](web/) |
| 9 | Testing strategy | [`docs/testing.md`](docs/testing.md), [`tests/`](tests/) |
| 10 | Simulator output format | [`docs/parameters.md`](docs/parameters.md) §4 |
| 11 | Allocation on the ESP32 over WiFi | [`cpp/ElevatorCore/`](cpp/ElevatorCore/), [`firmware/`](firmware/), [`elevator/remote/`](elevator/remote/), [`docs/results.md`](docs/results.md) §6 |
| 12 | Results | [`docs/results.md`](docs/results.md), [`results/summary.md`](results/summary.md) |

Supporting documents: [`docs/requirements.md`](docs/requirements.md) (requirements R1-R71, traced to the
statement and the contract), [`docs/decisions.md`](docs/decisions.md) (design decisions D1-D33 with their
justification).

## Repository layout

```
elevator/            Python package (standard library only)
  domain/ files/       value objects; strict reading and validation of every file
  gen/                 request generator
  core/                allocation core: motion, stop planner, timeline, car and fleet models, 3 allocators
  sim/                 event-driven simulator and metrics
  experiments/         paired experiment (compare)
  remote/              ESP client with PC fallback, fake ESP, C++ process driver, equivalence replay
  gui/                 GUI server and live session
web/                 GUI front end: plain HTML, CSS, JavaScript, no external resource
cpp/
  ElevatorCore/        C++17 allocation library (Arduino library layout), shared by PC and ESP32
  tools/alloc_cli.cpp  JSON-lines executable used by the tests and the fake ESP
  third_party/         ArduinoJson single header (MIT) and its licence
firmware/            ESP32 sketch (WiFi access point + HTTP server) and its README
tests/
  unit/ integration/   rules one by one; golden values, invariants, CLI, GUI
  equivalence/         Python vs C++ on recorded and random sequences, sanitizer run
  link/                fake ESP over HTTP, ESP client and fallback, optional firmware build and board tests
configs/             contract example, tiny-capacity test building, traffic/ settings (8 files)
results/             experiment outputs (compare.csv, summary.json, summary.md)
  board_test/          real ESP32 run: requests, output.csv and metrics.json with the board (esp/) and without (pc/)
docs/                documents listed above; docs/contract/ = class contract, unchanged
```

## Credits

The JSON contract in [`docs/contract/`](docs/contract/) (configuration format, messages, `requests.csv` and
`output.csv` formats) was agreed among the students of the course and is used unchanged. ArduinoJson
(Benoit Blanchon, MIT licence, [`cpp/third_party/ArduinoJson.LICENSE.txt`](cpp/third_party/ArduinoJson.LICENSE.txt))
is used for JSON in C++.

## Tools used

The requirements analysis, design, code, tests and documentation of this project were produced with Claude Code
(Anthropic) AI agents, working under the student's direction. The student chose the technical options, validated
every design decision (recorded with their dates in [`docs/decisions.md`](docs/decisions.md)), flashed and ran the
real ESP32 board, and reviewed the results. The golden test values were recomputed by hand from the contract
example ([`docs/testing.md`](docs/testing.md) §2.1). Other tools: Python standard library, Apple clang,
`arduino-cli` with the Espressif `esp32:esp32` core, Mermaid for diagrams.
