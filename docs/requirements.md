# Ex3 requirements: End-to-End design of a smart elevator system

**Sources, in order of authority**

| Code | Source | Status |
|---|---|---|
| S | Assignment statement (course material, **not published** in this repository, D33). `S L<n>` = line `n` of the plain-text copy of the course statement used during the analysis; `TD<n>` = To Do item | Binding |
| K | Shared class contract: `docs/contract/CONTRACT.md`. `K§<n>` = section | Answers TD6 ("agreed upon through the class"). A classmate reports that the professor approved it; **not verified** |
| C | Class discussion | Context only, **not binding** |

The statement has no Q&A section and no footnotes. Its "Guidelines" section is empty (see Q1).

## 1. Requirements

### 1A. Required by the statement: general

- **R1** [DESIGN] The deliverable is an end-to-end system covering three parts: simulator, optimization, and hardware (microcontroller + wireless communication). S L13-14: "simulator, optimization, and hardware (microcontrollers and wireless communication)"
- **R2** [FUNC] The system allocates one elevator, from a set of elevators in a multi-story building, to each call. S L8-10: "optimizing the allocation of an elevator upon a 'call'"
- **R3** [PERF] Allocation is done online, in real time: each decision uses only requests already received, never future ones. S L10-11: "The allocation should be done in real time (online)"
- **R4** [PERF] The objective to minimize is the overall "waiting time", defined as **the time from calling the elevator to arriving at the destination** (wait + ride, not only the wait for the car). S L11-12: "the time between calling an elevator and getting to the destination"
- **R5** [PROCESS] The work is treated as a system challenge, with the problem and requirements understood first. S L15-16: "make sure you fully understand the problem state and the requirements"

### 1B. Required by the statement: To Do list

- **R6** [PROCESS] TD1: a repository exists and holds the project. S L39: "Construct a repo"
- **R7** [DOC] TD2: a document defines the optimization problem of allocating an elevator when a destination floor is requested. S L40: "Define the optimization problem"
- **R8** [DESIGN] TD3: a high-level design defines the main software components. S L41: "Define the main software components"
- **R9** [DESIGN] TD3: that design supports both simulating the best method and running it on an ESP32. S L41-42: "both simulate the best method and actually implement it on a microcontroller (ESP32)"
- **R10** [DESIGN] TD4: a low-level design gives a detailed abstraction of the problem and the main classes. S L43: "a detailed abstraction of the problem and define the main classes"
- **R11** [DESIGN] TD4: for **each** main class, the main public methods **and their parameters** are listed. S L43-44: "for each define the main public methods and parameters"
- **R12** [DESIGN] TD5: the allocation method is designed and documented. S L45: "Design the allocation method"
- **R13** [DOC] TD6: a detailed list of **all** simulation parameters is defined, in JSON. S L46-47: "a detailed list of all the simulation parameters ... (make it in a JSON format)"
- **R14** [PROCESS] TD6: that list is the one agreed by the class (see 1D). S L46: "this should be agreed upon through the class"
- **R15** [FUNC] TD7: a time-based request list is defined with time, source and target. S L48: "time, src, target"
- **R16** [FUNC] TD7: an automatic generator produces time-based requests and takes the simulation JSON as input. S L48-49: "auto-generator of time-based requests that takes the simulation JSON as input"
- **R17** [FUNC] TD8: a complete simulation of a building runs with a set of elevators and a list of time-based requests. S L50-51: "Implement a complete Simulation of a Building"
- **R18** [PERF] TD8: the simulation tests the allocation method against total waiting time (as defined in R4). S L51: "should test the allocation method for optimizing total waiting time"
- **R19** [UI] TD8: a GUI shows the output allocation; its look is free, its existence is not. S L52: "The output allocation GUI is needed, but its design is open to your taste!"
- **R20** [DOC] TD9: a testing strategy is written. S L53: "Define a testing strategy"
- **R21** [FUNC] TD10: the simulator output keeps the request-list format and adds the allocation. S L54-55: "the same format as the time-based request list, just with an allocation"
- **R22** [FUNC] TD10: the output has a line for each stop, with the elevator ID. S L55: "a line for each stop (with elevator ID)"
- **R23** [FUNC] TD11: the allocation method itself runs on an ESP microcontroller. S L56: "Implement the allocation method on an ESP microcontroller"
- **R24** [FUNC] TD11: the ESP connects to the PC simulator over BLE or WiFi. S L56-57: "connect to your (PC) simulator via BLE or WiFi"
- **R25** [FUNC] TD11: the PC simulator sends source-destination requests to the ESP. S L57: "the PC (simulator) sends a source-destination request to the ESP"
- **R26** [DOC] TD12: the assignment ends with a short written description of the results. S L58: "write down a short description of the results"

### 1C. Statement "Features" (outside the To Do list; mandatory level UNCERTAIN, see Q2)

- **R27** [FUNC] Destination dispatch: the passenger gives the target floor **before** boarding, not an up/down direction. S L18-20: "passengers select their target floor beforehand". *Strongest of the three: TD2, TD7 and TD11 rely on it.*
- **R28** [FUNC] Grouping: passengers going to the same or adjacent floors are put in the same car, to cut unnecessary stops. S L20-21: "groups people going to the same or adjacent floors"
- **R29** [UI] The target floor is entered by keypad, keycard or mobile app. S L19-20: "using a keypad, keycard, or mobile app"
- **R30** [FUNC] Sensors track speed, position, weight load, vibrations and door obstructions. S L24-25: "sensors that track speed, position, weight load, vibrations, and door obstructions"
- **R31** [FUNC] Sensor data feeds the central control in real time and supports safe operation. S L25-26: "feeds directly into the building's central control network"
- **R32** [FUNC] Passenger patterns, rush hours and peak times are analyzed to assign the best car dynamically. S L27-29: "analyzes passenger patterns, rush-hour crowds, and peak traffic times"

### 1D. Required by the class contract (through R14)

**General, configuration**
- **R33** [NONFUNC] Times are decimal seconds since simulation start (t=0), not clock time. K§2
- **R34** [NONFUNC] Floors are integers (negative = basement, 0 = ground); speed is in floors/s, acceleration in floors/s², weight in kg. K§2
- **R35** [NONFUNC] Keys are English `snake_case`. K§2
- **R36** [ERROR] Any key not defined in the contract makes the file invalid, at every level. K§2
- **R37** [FUNC] `Floors` is accepted in both forms, for buildings and elevators: inclusive range `{"min","max"}`, or a non-empty list without duplicates (a car that skips floors). K§3
- **R38** [FUNC] The configuration root has exactly `seed` (integer) and `building`, both required. K§4
- **R39** [FUNC] The configuration is sent once, before any request, to both the algorithm and the generator. K§4
- **R40** [NONFUNC] Every random value comes from a generator initialized with `seed`; same file and seed give exactly the same run. K§4 (cross-simulator claim: Q9)
- **R41** [FUNC] `building` has `name`, `floors` and at least one elevator; `address` and `metadata` are optional. K§5
- **R42** [FUNC] `metadata` keys are all optional and limited to `building_type` (`office`, `residential`, `hotel`, `hospital`, `mixed`), `lobby_floor`, `occupants` (≥ 0), `timezone` (display only), `notes` (never parsed). K§6

**Elevator model**
- **R43** [FUNC] Each elevator has all 10 required keys: `id`, `floors`, `initial_floor`, `max_weight_kg`, `max_persons`, `door_open_s`, `door_close_s`, `max_speed_floors_per_s`, `acceleration_floors_per_s2`, `boarding_time_s`, within the schema limits. K§7
- **R44** [FUNC] Motion: constant acceleration up to max speed, cruise, then constant deceleration equal to the acceleration. K§7
- **R45** [FUNC] At t=0 each car stands at `initial_floor`, not moving, doors closed. K§7
- **R46** [FUNC] `door_open_s` runs from car stop to doors fully open; `door_close_s` from start of closing until the car can move. K§7
- **R47** [FUNC] Boarding time is **per passenger**, drawn from a normal distribution (`mean`, `std`), raised to `min` when lower, and the same time is used for exit. K§7
- **R48** [FUNC] A car never exceeds `max_persons` or `max_weight_kg`. K§7 (passenger weight is undefined: Q8)

**Messages**
- **R49** [FUNC] `ElevatorState` is sent by the device or simulator to the algorithm with `elevator_id`, `time_s`, `floor`, `queue`; `persons` and `load_kg` are optional. K§8
- **R50** [FUNC] While moving, `floor` is the last floor passed (integers only). K§8
- **R51** [FUNC] `queue` lists stops in order, first = next stop; empty = idle car. K§8
- **R52** [FUNC] The algorithm keeps its own model of each car and can correct it from `ElevatorState` (door delay, full car). K§8
- **R53** [FUNC] A `Request` is **one** passenger: `request_id` (unique in the run), `time_s`, `src`, `dst`. K§9
- **R54** [ERROR] If the assigned car arrives full, the passenger sends a new request with a new `request_id`. K§9
- **R55** [FUNC] A `Response` has exactly `request_id` and `elevator_id`. K§10
- **R56** [FUNC] An allocation is final (no reassignment), and the algorithm updates its internal queues. K§10

**CSV files**
- **R57** [FUNC] `requests.csv` is the generator's output and the simulator's input: UTF-8, separator `,`, decimal point `.`. K§11
- **R58** [FUNC] Its header is exactly `request_id,time_s,src,dst`. K§11
- **R59** [FUNC] Its rows are sorted by ascending `time_s`, then by `request_id`. K§11
- **R60** [FUNC] The `output.csv` header is exactly `request_id,time_s,src,dst,elevator_id,event,floor`. K§12
- **R61** [FUNC] `output.csv` has one row per passenger per event, three per request (`ASSIGN`, `PICKUP`, `DROPOFF`), and no lists inside cells. K§12
- **R62** [FUNC] `ASSIGN` = request time, at `src`; `PICKUP` = moment the doors opened at `src`; `DROPOFF` = moment the doors opened at `dst`. K§12
- **R63** [PERF] Metrics: wait = `PICKUP − ASSIGN`; ride = `DROPOFF − PICKUP`; **total = `DROPOFF − ASSIGN`**, the one to minimize (matches R4). K§12

**Rules the schema cannot check: "must be checked in code"** (K§13)
- **R64** [ERROR] Elevator IDs are unique. K§13.1
- **R65** [ERROR] Each elevator's floors are a subset of the building's floors. K§13.2
- **R66** [ERROR] `initial_floor` is one of that elevator's floors. K§13.3
- **R67** [ERROR] In a floor range, `max ≥ min`. K§13.4
- **R68** [ERROR] In `boarding_time_s`, `min ≤ mean`. K§13.5
- **R69** [ERROR] In each request, `src ≠ dst`, and at least one elevator stops at both. K§13.6
- **R70** [ERROR] `lobby_floor`, when present, is one of the building's floors. K§13.7
- **R71** [ERROR] The elevator in a `Response` stops at both `src` and `dst`. K§13.8

### 1E. Context from the class discussion (NOT binding, no R number)

- The contract was circulated as the agreed format; professor approval is reported by a classmate only.
- For the **previous** exercise, presentations lasted about 5 minutes: project, main architecture choices, then questions on difficulties, AI use, testing strategy and libraries. The room had no Internet. Nothing confirms the same for Ex3.
- Students report that the ESP board is supplied by the course.

### 1F. Project facts given by the student

- Works alone. Deadline: 27/12/2026 (announced on 21/12/2026).
- ESP32 board received the week of 20 December 2026: Waveshare ESP32-C6-Zero (ESP32-C6, WiFi; D28).

## 2. Priorities

The statement gives no grading weights and names no "main feature". What it does stress:
1. **System view**: "addressed as a system challenge" (R5), simulator + optimization + hardware together (R1).
2. **Understanding and design first**: the title and goal say "design"; TD2 to TD7 and TD9 all say "define" or "design".
3. **One objective**: call-to-destination time, decided online (R3, R4), tested by simulation (R18).
4. **Real implementation**: a "complete" simulation (R17) and the method on a real ESP (R23 to R25).
5. **GUI**: needed, but its style is free (R19).

## 3. Step-by-step plan (statement order)

1. Settle the open questions that change the design (section 6).
2. TD1: set up the repo (R6).
3. TD2: define the optimization problem (R7, R3, R4).
4. TD3, TD4: high-level, then low-level design (R8 to R11).
5. TD5: design the allocation method (R12, R27, R28, R56).
6. TD6: adopt the contract; implement schema checks and the K§13 checks (R13, R14, R33 to R48, R64 to R71).
7. TD7: request list and generator (R15, R16, R57 to R59).
8. TD9: write the testing strategy (R20). Listed after TD8, but useful before coding it.
9. TD8, TD10: simulation, output file, GUI (R17 to R19, R21, R22, R44 to R63).
10. TD11: ESP allocation and wireless link (R23 to R25, R39, R49 to R56). The real board is needed only from here.
11. TD12: run the experiments and write the results (R26).
12. Submit by 27/12/2026 (Q3).

## 4. Traps

- **"Waiting time" is misleading**: it includes the ride (R4). Optimizing or reporting only the wait answers the wrong question.
- **Online**: the request file is known in advance to the simulator, but the algorithm must not see future rows (R3).
- **The ESP must run the algorithm**, not just relay messages or display results (R23).
- **The ESP also needs the configuration** before the first request (R39), although TD11 mentions only requests.
- **The generator's input is the simulation JSON** (R16), but the contract has no traffic parameters and forbids extra keys (R36). See Q6.
- **Naming**: the statement says `target`, the contract says `dst`. Files use `dst` (R58).
- **Exact headers and sort order** (R58 to R60). `request_id` is a string, so a text sort puts `R10` before `R2`.
- **Output times are door-open moments**, not boarding or car-stop moments (R62).
- **Cars may skip floors** (R37): not every car can serve every request (R71). The example configuration has such a car.
- **Negative floors** are valid, and floor 0 is a real floor (R34).
- **Short trips** may never reach max speed (R44).
- **Schema validation is not enough**: eight rules must be coded (R64 to R71).
- **Easy to forget, said only once**: testing strategy (R20), results description (R26), parameters of public methods (R11), GUI (R19).
- **Picture on page 1**: it compares FCFS, SCAN and DD ("Same Destination Together") on identical buildings, with a race panel (capacity 6, passengers served out of 36). The text never asks for this comparison (Q4).
- **Public repo**: no personal data and no WiFi password.

## 5. External resources

`docs/supplementary/` does not exist: **no linked resource is stored locally**, and none was opened for this analysis. The PDF links no form, shared folder or example file. All 15 links (13 distinct) are background reading.

| Feature | Label in PDF | Link |
|---|---|---|
| Destination dispatch | paper 1 | https://dl.acm.org/doi/10.1145/3787256.3787267 |
| | paper 2 | https://www.mdpi.com/2571-5577/8/5/132 |
| | paper 3 | https://arxiv.org/pdf/2210.00065 |
| | paper 4 | https://ieeexplore.ieee.org/document/11452978 |
| | paper 5 | https://www.sciencedirect.com/science/article/abs/pii/S1474034621000409 |
| | "Schindler Elevator Corp. overview" (the URL is an NPR article) | https://www.npr.org/2007/01/11/6799860/smart-elevators-a-faster-way-up-and-down |
| | general 1 | https://medium.com/@anuragkumbhare2043/designing-a-smart-elevator-system-lift-scheduling-at-scale-b9b26e008e88 |
| | general 2 | https://www.avigilon.com/blog/smart-touchless-elevator-access-control |
| | general 3 | https://elevatormart.com/blogs/hidden-technology-that-controls-modern-elevators |
| | general 4 | https://indeema.com/blog/smart-lift-systems-in-2025-how-office-building-elevators-get-smarter-indeema-software |
| | simulation video | https://www.youtube.com/watch?v=CyE4R8T1id0 |
| Sensors | 1 | https://www.bsbasansor.com.tr/en-us/blog/smart-elevators-and-their-development-in-the-world |
| | 2 | same as general 3 |
| AI and traffic | 1 | https://elmasryaitaly.com/2024/08/18/smart-elevator-control-systems-how-they-work-and-their-benefits/ |
| | 2 | same as sensors 1 |

Local files: `docs/contract/CONTRACT.md` (Hebrew), `docs/contract/elevator-contract.schema.json`, `docs/contract/example.config.json`. The two JSON files match the copies inside `CONTRACT.md`.

## 6. Open questions and their status at submission

Each question is followed by how it was settled. No answer from the professor is recorded; the decisions cited
were validated by the student ([`decisions.md`](decisions.md), mapping in its section 7).

**Statement**
- **Q1** "Guidelines" contains only an empty item "1.". Is content missing, or is there a newer version?
  *Status at submission:* Not answered; the statement was used as published, with its empty "Guidelines" item.
- **Q2** Are the three "Features" mandatory, or background? In particular: input device (R29), sensors with no contract field (speed, vibrations, door obstructions: R30), "AI" (R32).
  *Status at submission:* D9: destination entry, grouping and simulated position/speed/load/door sensors built, plus a "door blocked" button; vibrations, keycard, app and prediction documented only; no machine learning (D6).
- **Q3** Exact deadline, submission channel, what to submit, and whether there is a demo or presentation?
  *Status at submission:* Deadline 27/12/2026, given by the student (section 1F). Demo plan and cut order: D14. Channel: outside this repository.
- **Q4** "The best method" (TD3): must several methods be compared (FCFS, SCAN and DD, as in the picture)? Which baselines?
  *Status at submission:* D12: three allocation methods (cost, round robin, nearest) compared on 4 profiles × 2 loads × 20 seeds; FCFS and SCAN explained, not raced.
- **Q5** Is "overall waiting time" a sum or an average? Is fairness (longest wait) considered? Is there a response-time limit for "real time"?
  *Status at submission:* D12: mean total time per passenger (same ranking as the sum), with 95th percentile and maximum reported; D10: simulated clock stops during a decision, round-trip target under 500 ms.

**Contract**
- **Q6** Where do generator parameters (arrival rate, number of requests, duration, traffic profile) go, since the JSON has none and extra keys are forbidden?
  *Status at submission:* D5, D19: contract unchanged; optional separate traffic file (`profile`, `duration_s`, `num_requests`).
- **Q7** Full car (R54): the new ID restarts the clock and leaves the first request without `PICKUP`/`DROPOFF`, against "three rows per request" (R61). How are such passengers counted, and when is the new request sent?
  *Status at submission:* D8, D17: new ID `<id>-retry<n>` when the full car departs; total time counted from the first `ASSIGN`; refusals reported.
- **Q8** `max_weight_kg` is required, but no passenger weight exists. How is it applied?
  *Status at submission:* D18: constant 75 kg per passenger.
- **Q9** "Same seed, same run in any simulator" (K§4): no random algorithm or draw order is specified, and languages differ. What level of reproducibility is expected?
  *Status at submission:* D20: same seed gives the same run in this simulator; exchanging `requests.csv` is the cross-simulator solution.
- **Q10** `Response` does not say where the stops go in the queue. Who orders the stops, the simulator or the algorithm?
  *Status at submission:* D7: the algorithm and the simulator apply the same sweep rule (annex A of `decisions.md`).
- **Q11** Messages have no `type` field, and no transport, framing or acknowledgement is defined. How are they told apart on the wireless link?
  *Status at submission:* D11: HTTP, one route per message type, contract objects sent unchanged.
- **Q12** "A line for each stop" (TD10) versus one row per passenger per event (K§12): is the contract's reading accepted?
  *Status at submission:* D24: one row per passenger per event, as in K§12; rows sharing car, floor and time form one stop.
- **Q13** Row order of `output.csv`, number of decimals, and numeric or text order for equal-time `request_id` are not specified.
  *Status at submission:* D24 (time order, then order of occurrence, 3 decimals) and D19 (IDs in time order, so text and numeric order agree).
- **Q14** Expected behavior when a file or message breaks a rule (R36, R64 to R71): reject the whole file, or skip the row?
  *Status at submission:* D25: an invalid file is rejected as a whole with every error listed; an invalid message gets HTTP 400.
- **Q15** When is `ElevatorState` sent (period or events)?
  *Status at submission:* D15: two state messages per stop (doors fully open; departure or idle).
- **Q16** What happens when a passenger arrives while doors are open or closing, and do exits come before entries?
  *Status at submission:* D21: exits first, then entries; a passenger assigned while doors are open boards at once; closing doors reopen.
- **Q17** Is the professor's approval of the contract confirmed, and is this its final version (it has no version number)?
  *Status at submission:* D5: contract used unchanged; the professor's approval is still reported by a classmate only, not verified.

**Hardware**
- **Q18** Which ESP32 model, and does it support the chosen link? BLE or WiFi: any preference from the course?
  *Status at submission:* D2, D11, D28: WiFi with the board's own access point; board Waveshare ESP32-C6-Zero.
- **Q19** What if the ESP is disconnected or does not answer in time?
  *Status at submission:* D10: the PC runs the same algorithm in parallel and takes over after 1 s plus one retry, with a visible "PC fallback" banner.
