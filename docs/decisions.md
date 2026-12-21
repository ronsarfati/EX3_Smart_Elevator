# Ex3 decisions: smart elevator system

`R<n>` and `Q<n>` refer to `docs/requirements.md`; `K§<n>` to `docs/contract/CONTRACT.md`; `TD<n>` to the statement's To Do items.
Status: `VALIDATED` = accepted by the student (D1-D6 on 17/12/2026, D7-D33 on 20/12/2026). Every decision below is validated.
**[ASK]** = was worth asking the professor (list and status in section 6). Entries are ordered by importance.
"As built" notes record how the implementation applied a decision, without changing it.

## 1. Decisions that needed the student's judgement (all validated on 20/12/2026)

| # | Question | Answer | What a different answer would have changed |
|---|---|---|---|
| D7 | In what order does a car serve its stops? | Sweep: finish the current direction, then reverse; everyone waiting at a stop boards | Results, both implementations, all test data |
| D8 | What happens to passengers refused by a full car? | New request ID when the car leaves; time is still counted from the original call | The main metric under heavy traffic |
| D9 | Which "Features" are really built? | Destination entry, grouping, position/speed/load/door monitoring, one "door blocked" button; no vibrations, no prediction | Workload; risk if the features are graded |
| D10 | Who controls time, and what if the ESP fails? | The simulator's clock waits for the ESP; the PC runs the same algorithm in parallel and takes over on failure | Live demo, link design |
| D11 | How do PC and ESP talk? | HTTP, with the ESP as server on its own WiFi network | Firmware, fake ESP |
| D12 | What is measured and compared? | Mean total time, 3 allocation methods, 4 traffic profiles, 20 seeds; FCFS/SCAN explained but not raced | Results chapter, possible extra work |
| D13 | What does the GUI show? | One animated building, live request entry, and a results chart | GUI workload |
| D14 | What is the minimum for the demo, and what is cut first? | Simulator, 3 methods, output file, GUI and ESP link; extras are cut in a fixed order | Planning |

D15 to D33 are technical defaults, accepted in bulk by the student on 20/12/2026.

## 2. Already validated

| D | Question | Options considered | Choice | Justification | Impact | Status |
|---|---|---|---|---|---|---|
| D1 | Language split | Python + C++; C++ everywhere; MicroPython on the ESP | Python simulator; allocation algorithm ported to C++ on the ESP32; automated equivalence test on identical requests | R9, R23. Precision: the test also compares costs and planned queues, since comparing only the chosen cars can hide a bug (D16) | Two implementations of one specification (annexes A to C) | VALIDATED |
| D2 | Wireless link | WiFi; BLE | WiFi, with the ESP32 able to create its own network; a fake ESP32 on the PC | R24; demo possible without Internet | D11, D22, D23 | VALIDATED |
| D3 | Allocation method | Least added time; round robin; nearest car | Least added total time, for the new passenger plus those already assigned; compared with the two others | R4, R12, R18, R28: sharing a stop costs little, so grouping appears naturally | Annex C | VALIDATED |
| D4 | GUI technology | Browser; desktop toolkit | Browser GUI working offline | R19 | D13, D25 | VALIDATED |
| D5 | Contract and generator settings | Extend the JSON; separate file | Contract unchanged; generator settings in a small separate file | R14, R36 | D19 | VALIDATED |
| D6 | "AI" and sensors | Machine learning; rules | No machine learning; simulated sensors; several traffic profiles | R30, R32, read as background features (Q2) | D9, D12 | VALIDATED |

## 3. Key decisions

| D | Question | Options considered | Choice | Justification | Impact | Status |
|---|---|---|---|---|---|---|
| D7 | **Stop order** (Q10): who orders the stops, and how? | (a) Sweep (directional collective). (b) Cheapest insertion of `src` and `dst`. (c) FCFS | (a), exact rule in **annex A**. The simulator and the algorithm both apply it. The queue is **recomputed from scratch** from the passenger list, never patched. Boarding ignores direction: at a stop, everyone assigned to this car and waiting there boards | K§10 returns only a car ID while the algorithm "updates its internal queues", so both sides need one shared rule. (a) uses integers only, so two languages agree; (b) depends on cost ties and can keep postponing a passenger; (c) wastes travel. Boarding without direction fits a `queue` of plain floors (R51) | `StopPlanner` in both languages; best-tested unit of the project. Another group's simulator may order stops differently: then estimates are approximate, but answers stay valid | VALIDATED |
| D8 | **Full car** (Q7) **[ASK]** | (a) Follow the contract and link the IDs. (b) Keep the passenger waiting under the old ID. (c) Assume it never happens | (a). When the full car **departs**, the simulator sends a new request `<id>-retry1` (then `-retry2`...). Passenger total = last `DROPOFF` − **first** `ASSIGN`. The number of retries is reported. The abandoned ID keeps its single `ASSIGN` row | R54 imposes the new ID; R4 counts from the real call, so restarting the clock would flatter bad methods. Sending it earlier would loop: the same full car is still at the floor. Boarding is in assignment order until full | Documented exception to "three rows per request" (R61). When it can happen: see D17. Refinement (20/12→21/12/2026, validated by the student): no abort after 50 refusals; refusals counted and reported (max per passenger, passengers affected); safety guard at 10 000 for bugs only | VALIDATED |
| D9 | **Features in scope** (Q2) **[ASK]** | (a) To Do list only. (b) Small simulated version. (c) Everything | (b). *Built*: destination entry (form in the GUI acting as the keypad, R27, R29); grouping through the cost (R28); per-car panel with position, speed, load and door phase, computed by the simulator (R30, R31). *Small extra*: a "door blocked" button that holds a door 5 s longer, to show the algorithm correcting itself from state messages (R52). *Documented only*: vibrations, keycard, mobile app, traffic prediction | These are in "Features", not in the To Do list; the contract has no field for speed, vibrations or obstruction, and extra keys are forbidden (R36), so these values stay between simulator and GUI. A random vibration number would prove nothing | GUI panel; one optional simulator command | VALIDATED |
| D10 | **Time control and ESP failure** (Q5, Q19) | (a) Simulated clock stops during each decision. (b) Real time. On failure: stop, or PC takes over | (a). Decisions take 0 s of simulated time; the GUI only chooses the playback speed (x1, x5, x20). The algorithm reads only `time_s` from messages, never a real clock. The PC algorithm runs **in parallel**, records the ESP's decisions and compares. No valid answer after 1 s, plus one retry: the PC takes over until the end of the run, with a visible "PC fallback" banner. Real round-trip time is measured | R3 (online) means no future knowledge, which holds. A stopped clock makes ESP and PC runs identical and testable. The parallel copy gives a live equivalence check and an instant fallback. If the ESP's answer is valid but differs, it is followed and counted as a mismatch | Interface separates `choose(request)` from `commit(request, elevator)`. The ESP repeats its answer if a `request_id` is sent twice, without counting it twice. The GUI must stay responsive while waiting. Target: round trip under 500 ms | VALIDATED |
| D11 | **Protocol and framing** (Q11) | (a) HTTP. (b) TCP, one JSON per line plus envelope. (c) WebSocket. (d) UDP | (a), ESP = server: `POST /config` (resets everything), `POST /request` (body `Request`, reply `Response`), `POST /state` (body `ElevatorState`), `GET /status` (counters). Network: the ESP's own access point only | The URL gives the message type, so contract objects stay **exactly** as defined, with no envelope. HTTP already provides framing, acknowledgement and errors, exists in both standard toolkits, and can be tested by hand. (b) is faster but needs our own framing and reconnection; (c) needs a library on both sides; (d) loses messages. A single network mode avoids campus WiFi and real credentials | One connection per message, so slower, but enough here. The laptop loses Internet while connected: nothing in the demo may need it | VALIDATED |
| D12 | **Evaluation** (Q4, Q5) **[ASK]** | (a) One scenario. (b) Small paired experiment. (c) Also race FCFS/SCAN/DD as in the picture | (b): 3 methods x 4 profiles x 2 loads (light, heavy) x 20 seeds on the example building; every method gets the same requests. Main metric: **mean total time** per passenger. Also: mean wait, 95th percentile, maximum, number of stops, retries. Report the mean paired difference with a 95% interval. FCFS and SCAN are explained, not raced | With a fixed passenger list, mean and sum rank methods identically. FCFS and SCAN order the stops of **one** car; they do not choose a car, so they are not alternatives to D3. Our stop order is a SCAN variant and destination dispatch is the picture's third building. Percentile and maximum show unfairness, which is not optimized | `compare` command and results table. Loads are fixed once, before looking at the ranking. Cases where a simple method wins are reported | VALIDATED |
| D13 | **GUI scope** | (a) Replay of `output.csv` only. (b) Live view of one building plus results chart. (c) Three buildings racing side by side | (b): shafts, cars, waiting and riding passengers, stop queues, sensor panel, last decision with the cost of each car, speed control, request form, ESP/PC indicator; static comparison chart from D12 | R19 requires a GUI showing the allocation; showing each car's cost makes the method easy to explain. (c) is attractive but optional | Local Python server, browser asks for the state about 5 times per second | VALIDATED |
| D14 | **MVP and cut order** **[ASK]** for demo conditions | Everything; MVP then extras | MVP: R6 to R26 with D7 to D13, without extras. Cut first, in order: side-by-side race (not planned), door-blocked button, sensor panel beyond position and load, second test building. Never cut: equivalence test, fallback, documents. Demo: about 5 minutes, live ESP, with the fake ESP and a recorded video as backups | One student, about 4 weeks, everything must be explained orally. Demo format for this exercise is unknown (Q3) | Work plan; the ESP part starts with the fake ESP and does not wait for the board | VALIDATED |

## 4. Technical defaults (accepted in bulk on 20/12/2026)

### 4A. Algorithm and simulation

| D | Question | Options considered | Choice | Justification | Impact | Status |
|---|---|---|---|---|---|---|
| D15 | When is `ElevatorState` sent (Q15), and can the algorithm rebuild what it needs? | (a) Periodic. (b) At events. (c) Before each request | (b), exactly two moments per stop: **doors fully open** (`queue[0] == floor`) and **departure, or doors closed with nothing to do** (that floor already removed). Also sends `persons` and `load_kg`. Details in **annex B** | The queue alone is **not** enough: it does not say who waits or who rides. The algorithm knows this from its own assignments. The state adds what it cannot know: real durations. Motion has no randomness, so two events per stop are sufficient, and the phase is readable without extra fields | Boarding durations reach the algorithm only through their effect, after the fact. Queue received ≠ queue planned: counted, and zero in our own tests | VALIDATED |
| D16 | Ties and numeric differences between Python and C++ | (a) Floats with tolerance. (b) Integer milliseconds. (c) Fixed decimals | (b). Each decimal input is first rounded to 1/1000 (`floor(x*1000+0.5)`), including speed and acceleration. Travel tables per distance are computed once, then rounded to ms. All later sums and comparisons are 64-bit integers. Equal cost: first car in configuration order | A tolerance only moves the problem to its own border. Rounding inputs first also removes differences between JSON parsers. The test compares the tables too, so any difference is visible at its source | Speed or acceleration below 0.001 is rejected. C++ is compiled without fused multiply-add (`-ffp-contract=off`) | VALIDATED |
| D17 | Capacity in the allocation: when can a car really be full? | (a) Ignore. (b) Check the whole plan. (c) Plan second trips | (b) for **all three methods**: keep cars serving both floors whose plan, with the new passenger, never exceeds capacity at any stop. If none remains, apply the method to all cars serving both floors | The algorithm knows every assignment, and loads do not depend on random durations. With this filter a car is full only when **every** possible car is saturated (or with another group's simulator). The same filter for baselines keeps the comparison about the choice rule only | Forced overflow must be tested explicitly. Known limit: under saturation, estimated costs are optimistic | VALIDATED |
| D18 | Passenger weight (Q8) | Ignore; constant 75 kg; random | Constant 75 kg. Effective capacity = `min(max_persons, floor(max_weight_kg / 75))`; `load_kg` = 75 x persons | No contract field gives a weight. 75 kg is consistent with the example: 1000 kg gives 13 persons and 1600 kg gives 21, for limits of 13 and 20 | A car unable to carry one person is rejected with a clear message | VALIDATED |
| D19 | Generator (Q6) | Options in the command line; separate JSON | Optional `traffic.json`: `profile` (`up_peak`, `down_peak`, `lunch`, `interfloor`), `duration_s`, `num_requests`. Defaults exist, so the simulation JSON alone is enough. Times: N uniform draws, sorted. Shares from lobby / to lobby / other: 90/0/10, 0/90/10, 45/45/10, 0/0/100. Only trips that some car can serve | R16: "takes the simulation JSON as input". Fixing N makes runs comparable. Lobby = `lobby_floor`, else 0 if it exists, else the lowest floor | Equal times are avoided by adding 1 ms; IDs `R1`, `R2`... follow time order, so text and numeric order never conflict (R59) | VALIDATED |
| D20 | Randomness (Q9) | One shared stream; one draw per passenger | Before the run, one standard normal value `z` per passenger, in file order. Boarding time = `max(min, mean + std*z)` of the car taken, rounded to ms, reused for exit and kept after a retry. Two named streams from `seed`: requests and boarding | R47. Draws do not depend on the allocation, so methods face the same passengers. The algorithm uses `mean` only | Same seed, same run in **our** simulator. Identical runs across different simulators (K§4) are impossible without a specified generator; exchanging `requests.csv` is the practical solution. The 20 seeds of D12 replace the configuration's seed in memory | VALIDATED |
| D21 | Doors and boarding (Q16) | Ignore late arrivals; reopen doors | Exits first, then entries, one person at a time. Assigned while doors are open: boards now, `PICKUP` = request time (wait 0). While closing: doors reopen (full `door_open_s`). A full car does not reopen. Idle cars close their doors and stay where they are | Wait can never be negative (R63). Reopening makes the stop order independent of the open/closing phase, which the algorithm cannot see | Annex B. Parking cars at the lobby is a possible improvement, not built | VALIDATED |
| D22 | Baselines | Various | Round robin: next allowed car after the last one chosen, in configuration order. Nearest: smallest distance from the car's first reachable floor (annex A) to `src`; tie = configuration order | Simple and well known; same filter (D17), stop order and passengers as the main method | Three classes behind one `Allocator` interface | VALIDATED |
| D23 | Simulation engine | Fixed time step; event-driven | Event-driven. At equal times: car events, then retries, then new requests; cars in configuration order. The run continues until everyone is delivered | Exact and fast; order fully defined, so runs are reproducible | The engine never reads the real clock; the GUI asks it to advance | VALIDATED |

### 4B. Files and errors

| D | Question | Options considered | Choice | Justification | Impact | Status |
|---|---|---|---|---|---|---|
| D24 | `output.csv` (Q12, Q13) | Group by request; chronological | Sorted by time, then by order of occurrence; times with 3 decimals. One row per passenger per event | R60 to R62; rows sharing car, floor and time describe one stop, which answers TD10. 3 decimals keep milliseconds exact; the contract sets no number | Equal-time input rows are accepted in text or numeric order and processed in file order | VALIDATED |
| D25 | Invalid data (Q14) | Reject all; skip bad rows | Files: reject the whole file before the run, listing every error. Messages: ESP replies HTTP 400; wrong or invalid `Response`: logged, then fallback (D10). GUI entry: refused with a message, run continues | K§2: an unknown key makes the **file** invalid. Silently skipped rows would falsify results | Handwritten validation in both readers; also rejects `true` as a number, NaN and text in numeric fields | VALIDATED |

### 4C. Technology, tests and deliverables

| D | Question | Options considered | Choice | Justification | Impact | Status |
|---|---|---|---|---|---|---|
| D26 | Python dependencies | FastAPI, jsonschema...; standard library | Python 3.11 or later (3.15 installed). Runtime: **standard library only**. Development: `pytest`. As built: the tests use the standard library `unittest` instead, so nothing at all is installed; pytest can still run them ([`testing.md`](testing.md) §5) | Nothing to install for the demo; no risk with a very recent Python; less to explain | Validation handwritten, checked against the contract's example | VALIDATED |
| D27 | GUI stack | Framework; plain HTML/JS | `http.server` on `127.0.0.1` only; plain HTML, CSS and JavaScript stored in the repository, no CDN | D4 (offline). The browser talks to Python only, never to the ESP | No build step | VALIDATED |
| D28 | ESP toolchain (Q18) | Arduino; ESP-IDF. PlatformIO; Arduino IDE / `arduino-cli` | Arduino framework, built with the Arduino IDE or `arduino-cli`; one library, ArduinoJson | Simplest, well documented, independent of the Python version. Any ESP32 with WiFi works; ESP32-H2 and P4 have no built-in WiFi | **Check the model when collecting the board** (done: Waveshare ESP32-C6-Zero). The algorithm is plain C++ without Arduino code | VALIDATED |
| D29 | Fake ESP | Python algorithm behind HTTP; compiled C++ behind HTTP | Small Python HTTP server forwarding messages to the **same C++ code** compiled on the PC; options to delay or stop answering | Tests the real C++ and JSON code, the protocol and the fallback without the board | Needs a C++ compiler on the PC; those tests are skipped, visibly, if absent | VALIDATED |
| D30 | Testing strategy (TD9) | Unit only; layered | (1) Unit tests: validation, motion, stop order, cost. (2) Golden test: the contract's own example, `R1` picked up at 5.10 and delivered at 22.22. (3) Invariants on random runs: everyone delivered, capacity respected, no negative wait. (4) Python/C++ equivalence on recorded message sequences. (5) Link tests with the fake ESP, then the board | R20. The golden value was recomputed by hand with D16 and annex B: 22.217 s with the mean boarding time | Recorded sequences are replayed on the real board. As built: `tests/link/test_board_replay.py` (`BoardDriver`, skipped unless `ESP_ADDR` is set) has been run against the fake ESP; the real-board evidence is the scripted run in `results/board_test/` ([`results.md`](results.md) §6) | VALIDATED |
| D31 | Documents | One large file; one per topic | Markdown with Mermaid, in English, in `docs/`: `problem.md` (TD2), `design.md` (TD3, TD4), `allocation.md` (TD5), `parameters.md` (TD6, TD7, TD10), `testing.md` (TD9), `results.md` (TD12), plus `requirements.md`, `decisions.md` and a `README.md` mapping each TD to its file | Each To Do item is easy to find; readable directly on the repository site | R11: every main class has its public methods **and parameters** | VALIDATED |
| D32 | Repository layout and commands | | `elevator/` (Python), `web/`, `firmware/`, `tests/`, `configs/`, `results/`. Commands: `python -m elevator generate`, `run`, `compare`, `serve` | One command per use | `run` and `serve` accept `--esp <address>` | VALIDATED |
| D33 | Public repository and secrets | | WiFi password in an ignored `secrets.h`, with `secrets.example.h` committed. No personal data; the request form asks only for floors. Contract copied unchanged and credited to the class. Statement PDF not published | Public repository | Add `secrets.h` to `.gitignore` before the firmware is written | VALIDATED |

## 5. Annexes: exact rules shared by both languages

### Annex A. Stop order (D7)

Inputs: `p` = first floor where the car can still stop; `d` = direction (+1 or -1); riding passengers (`dst`); waiting passengers (`src`, `dst`).

**Finding `p` and `d`**
- *Car stopped at `f`* (doors opening, open, closing, or idle): `p = f`. `d` points to the first queue floor different from `f`. If the queue has none, `d` points from `f` to the new request's `src`, or to its `dst` when `src == f`.
- *Car moving* from floor `s`, departure time `t0`, toward `target`: `d` = sign of `target - s`. `p = s + d*k`, with `k` the smallest integer ≥ 1 such that `now - t0 <= brake(k)`, limited to the target. When braking has begun, the target is therefore fixed. The departure floor itself is already behind.
- With `v` = maximum speed and `a` = acceleration, for a distance `k`:

| Distance | Travel time `T(k)` | Start of braking `brake(k)` |
|---|---|---|
| `k < v²/a` (never reaches `v`) | `2*sqrt(k/a)` | `sqrt(k/a)` |
| `k >= v²/a` | `k/v + v/a` | `k/v` |

A nearer stop may be added while `now <= t0 + brake(k)`; arrival is then simply `t0 + T(k)`.

**Building the queue**: three passes, in directions `d`, `-d`, `d`.
1. The floors of a pass are: `dst` of riders lying in that direction, plus `src` and `dst` of waiting passengers **travelling** in that direction. In pass 1, only those whose `src` is at `p` or beyond.
2. Visit these floors in order of travel. At each floor: riders with this `dst` leave; then **all** waiting passengers with this `src` board, whatever their direction.
3. Passengers who boarded or left are no longer considered in later passes.

Result: every `src` comes before its `dst`; each passenger is served within three passes; a floor may appear twice in the queue. The order ignores capacity (checked separately, D17). Once a stopped car's doors have opened, its current floor leaves the *planned* queue; it stays first in the *reported* queue until departure (annex B).

| Situation | Queue |
|---|---|
| Going up, `p=5`, rider to 7; waiting 3→8 (behind) and 9→2 | `[7, 9, 2, 3, 8]` |
| Going up, `p=5`, rider to 9; waiting 9→2, 9→12, 4→10 | `[9, 12, 2, 4, 10]`: the 9→2 passenger boards at the first stop at 9 |
| Idle at 5; request 3→8 | `[3, 8]` |
| Doors open at 5, rider to 7; new request 5→6 | `[6, 7]`: boards immediately |

### Annex B. Timeline of a stop and state messages (D15, D21)

`car stops` → `door_open_s` → **doors fully open** → exits, then entries → closing for `door_close_s` → **departure or idle**

- `PICKUP` and `DROPOFF` = doors fully open (or request time for someone joining while doors are open).
- Contract example: request 3.10 + opening 2.0 = **5.10**; + boarding 1.2 + closing 2.5 + 7 floors (7/0.8 + 0.8/0.3 = 11.417) + opening 2.0 = **22.217**.
- An idle car assigned to its own floor opens its doors at once; otherwise it departs at once.

| Message | `floor` | `queue` | Algorithm's conclusion |
|---|---|---|---|
| Doors fully open | `f` | `[f, next...]` | Exchange passengers at `f`, in assignment order, up to capacity; forget the refused ones |
| Departure | `f` | `[next...]` | Moving since `time_s`; `persons` checks its own count |
| Closed, nothing to do | `f` | `[]` | Idle at `f` |

Between messages, the algorithm never assumes a departure it was not told about: if the estimated departure is past, it uses `now`. An exact duplicate of the last state is ignored.

### Annex C. Cost (D3)

For each allowed car, with `now` = request time:

`cost = (arrival of the new passenger - now) + sum over passengers already assigned and not delivered of (arrival with the new passenger - arrival without)`

- Arrival = doors fully open at `dst`, estimated with annexes A and B and the car's **mean** boarding time for each entry and exit.
- Doors open at the last report: if `now` is before the estimated end of boarding, a newcomer at this floor boards now; otherwise the doors are assumed to be closing and reopen.
- Lowest cost wins; tie: first car in configuration order.
- Known limit: the choice is best for the passengers known now. It does not anticipate future requests, as R3 requires, so it is not a global optimum.

## 6. Questions for the professor

1. Exact deadline, submission channel, demo or presentation, Internet in the room? Is the empty "Guidelines" section complete? (Q1, Q3)
2. Are the three "Features" mandatory, or background? (Q2, D9)
3. Is comparing allocation methods enough, or is the FCFS / SCAN / DD race of the picture expected? (Q4, D12)
4. Is the class contract approved and final, including its output format, and may generator settings stay in a separate file? (Q6, Q12, Q17)
5. Full car: may we measure time from the original call although the contract creates a new request? (Q7, D8)
6. Which ESP32 model is supplied, and is WiFi accepted without restriction? (Q18)

**Status at submission.** No answer from the professor is recorded in this repository. Each question was settled
by the decisions cited above, all validated by the student: D9 (features), D12 (comparison), D5 and D24 with the
contract unchanged (contract, output format, generator file), D8 (full car), D28 (board: Waveshare ESP32-C6-Zero,
WiFi). The deadline, 27/12/2026, was given by the student (Q3); the submission channel and demo format are
outside this repository.

## 7. Open questions mapped to decisions

| Q | Decision | Q | Decision | Q | Decision |
|---|---|---|---|---|---|
| Q1 | Section 6 | Q8 | D18 | Q15 | D15 |
| Q2 | D9 | Q9 | D20 | Q16 | D21 |
| Q3 | D14, section 6 | Q10 | D7 | Q17 | D5, section 6 |
| Q4 | D12 | Q11 | D11 | Q18 | D28 |
| Q5 | D10, D12 | Q12 | D24 | Q19 | D10 |
| Q6 | D5, D19 | Q13 | D19, D24 | | |
| Q7 | D8, D17 | Q14 | D25 | | |
