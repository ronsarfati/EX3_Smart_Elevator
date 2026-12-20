# Smart elevator system: end-to-end design

Course assignment Ex3, "Introduction to Software Engineering (OOP/OOD)": end-to-end design of a smart elevator
allocation system. Passengers enter their **destination floor** before boarding (destination dispatch); the
system assigns each call to one car, online, so as to minimize the mean **total time from the call to arrival
at the destination** (wait + ride). The project contains a Python event-driven simulator with a browser GUI,
an allocation method based on the least added total time compared with two baselines, and the same allocation
algorithm ported to C++ and running on an ESP32 that the simulator queries over WiFi.

## Status

**In progress: simulator being implemented; ESP32 board not yet tested.**
The requirements, decisions and design documents are complete. The commands below are the planned interface
([`docs/design.md`](docs/design.md) §3); they become available as the implementation tasks of design §12 are
completed. No result has been measured yet ([`docs/results.md`](docs/results.md)).

## Scope

- **In**: destination entry (GUI form acting as the keypad), grouping through the cost function, simulated
  sensors (position, speed, load, door phase), a "door blocked" button, three allocation methods, ESP32 link with
  automatic PC fallback, experiments on four traffic profiles (decisions D9, D12, D13).
- **Out** (documented only): vibration sensors, keycard and mobile app, traffic prediction or machine learning
  (D6, D9).

## Quick start

Requirements: Python 3.11 or later, standard library only (D26). For the C++ tests and the fake ESP: a C++17
compiler (`clang++` or `g++`). For the board: Arduino IDE or `arduino-cli` with the ESP32 core and ArduinoJson
(D28).

```
# 1. Generate a request list from the class configuration (optional traffic settings)
python -m elevator generate --config configs/example.config.json --traffic configs/traffic/up_peak_light.json --out requests.csv

# 2. Simulate with a method (cost | round_robin | nearest); writes output.csv and metrics.json
python -m elevator run --config configs/example.config.json --requests requests.csv --method cost --out results/output.csv

# 3. Compare the three methods (4 profiles x 2 loads x 20 seeds)
python -m elevator compare --config configs/example.config.json --traffic-dir configs/traffic --seeds 20 --out results/

# 4. GUI in the browser (offline), then open http://127.0.0.1:8000
python -m elevator serve --config configs/example.config.json --requests requests.csv

# 5. Without the board: fake ESP on 127.0.0.1:8080, running the real C++ algorithm
python -m elevator fake-esp
python -m elevator run --config configs/example.config.json --requests requests.csv --esp 127.0.0.1:8080

# 6. With the board: join the ESP32's own WiFi network, then
python -m elevator serve --config configs/example.config.json --requests requests.csv --esp 192.168.4.1

# Tests (standard library; pytest also works if installed)
python -m unittest discover -s tests -v
```

Firmware: copy `firmware/elevator_esp32/secrets.example.h` to `secrets.h` (ignored by git), set the access point
name and password, then build and flash as described in `firmware/README.md`.

## Assignment To Do list → files

| To Do | Item | Where |
|---|---|---|
| 1 | Repository | this repository |
| 2 | Optimization problem | [`docs/problem.md`](docs/problem.md) |
| 3 | High-level design (components, simulation and ESP32) | [`docs/design.md`](docs/design.md) §1 |
| 4 | Low-level design (classes, public methods and parameters) | [`docs/design.md`](docs/design.md) §2-§8 |
| 5 | Allocation method | [`docs/allocation.md`](docs/allocation.md) |
| 6 | Simulation parameters in JSON (class contract) | [`docs/parameters.md`](docs/parameters.md) §1, [`docs/contract/`](docs/contract/) |
| 7 | Time-based request list and generator | [`docs/parameters.md`](docs/parameters.md) §2-§3, `elevator/gen/` |
| 8 | Simulation and GUI | `elevator/sim/`, `elevator/gui/`, `web/` |
| 9 | Testing strategy | [`docs/testing.md`](docs/testing.md), `tests/` |
| 10 | Simulator output format | [`docs/parameters.md`](docs/parameters.md) §4 |
| 11 | Allocation on the ESP32 over WiFi | `cpp/ElevatorCore/`, `firmware/elevator_esp32/`, `elevator/remote/` |
| 12 | Results | [`docs/results.md`](docs/results.md) |

Supporting documents: [`docs/requirements.md`](docs/requirements.md) (requirements R1-R71, traced to the
statement and the contract), [`docs/decisions.md`](docs/decisions.md) (design decisions D1-D33 with their
justification).

## Repository layout

```
elevator/        Python package (simulator, allocation core, generator, experiments, ESP client, GUI server)
web/             GUI front end: plain HTML, CSS, JavaScript, no external resource
cpp/             C++17 allocation library (Arduino library layout) and alloc_cli for PC tests
firmware/        ESP32 sketch (WiFi access point + HTTP server)
tests/           unit, integration, equivalence (Python vs C++) and link tests
configs/         configurations (contract example, test buildings) and traffic settings
results/         generated outputs
docs/            documents listed above; docs/contract/ = class contract, unchanged
```

## Credits

The JSON contract in [`docs/contract/`](docs/contract/) (configuration format, messages, `requests.csv` and
`output.csv` formats) was agreed among the students of the course and is used unchanged. The ArduinoJson library
(MIT licence) is used for JSON in C++.

## Tools used

The requirements analysis, design, code and documentation of this project were produced with Claude Code
(Anthropic) AI agents, working under the student's direction. The student chose the technical options, validated
every design decision (recorded in `docs/decisions.md`) and reviews the results. The golden test values were
recomputed by hand from the contract example (`docs/testing.md` §2.1).
