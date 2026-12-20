# Allocation method (To Do 5)

This document describes how a car is chosen for each call (TD5, R12). The problem it solves is defined in
[`problem.md`](problem.md). The exact, implementation-level rules (shared by the Python simulator and the C++
code on the ESP32, D1) are in [`design.md`](design.md) §2 and in the annexes of [`decisions.md`](decisions.md).

## 1. Overview

Three methods share one interface (`Allocator`: `configure`, `on_state`, `choose`, `commit`, design §5.4) and
everything except the final pick rule (D22, Template Method in `FleetAllocator`):

| Method | Pick rule | Role |
|---|---|---|
| `cost` | least **added total time** (new passenger + passengers already assigned) | main method (D3) |
| `round_robin` | next allowed car after the last one chosen, in configuration order | baseline (D22) |
| `nearest` | smallest distance from the car's first reachable floor to `src` | baseline (D22) |

All three use the same car model, the same stop planner, the same capacity filter and see the same passengers,
so a comparison measures the pick rule only (D17, D22).

```mermaid
flowchart TD
  R["Request (request_id, time_s, src, dst)"] --> E["For each car, in configuration order"]
  E --> S{"Serves src and dst?"}
  S -- no --> X["not eligible"]
  S -- yes --> P["Copy the car model, add the passenger,<br/>replan stops (sweep), estimate arrivals"]
  P --> C["cost, distance, capacity_ok, queue"]
  C --> F{"Any eligible car with capacity_ok?"}
  X --> F
  F -- yes --> K["candidates = eligible and capacity_ok"]
  F -- no --> O["candidates = all eligible, overflow = true"]
  K --> PK["Pick rule of the method<br/>(tie: configuration order)"]
  O --> PK
  PK --> D["Response (request_id, elevator_id)"]
  D --> CM["commit: the passenger is added to the model of that car (final, R56)"]
```

## 2. The car model

The allocator keeps its own model of every car (R52, design §2.5): phase (`IDLE`, `OPENING`, `AT_FLOOR`,
`MOVING`), floor, riders, waiting passengers, and the planned stop queue. It is updated in two ways only:
- `commit`: a passenger is added to the chosen car;
- `on_state`: an `ElevatorState` report (doors fully open, departure, idle; D15, annex B) tells what really
  happened: who left, who boarded, who was refused, when the car moved.

The model never reads a real clock: time comes only from the `time_s` of messages (D10). All times are integer
milliseconds (D16), so Python and C++ give identical results.

## 3. Stop planner (sweep, D7)

The stop order of a car is recomputed from scratch from its passenger list each time it changes (D7, design §2.4):

1. Find the anchor: the first floor `p` where the car can still stop and its direction `d` (annex A; a moving
   car can add a nearer stop only before braking starts).
2. Three passes, in directions `d`, `-d`, `d`. A pass visits, in travel order, the destinations of riders lying in
   that direction and the source and destination of waiting passengers travelling in that direction (pass 1:
   only those ahead of `p`).
3. At each floor, riders for that floor leave, then **everyone** waiting there boards, whatever their direction.

Every source comes before its destination and every passenger is served within three passes. The simulator
applies the same rule, so the model's prediction matches the simulation when boarding times equal their mean.

Examples (annex A):

| Situation | Queue |
|---|---|
| Going up, `p = 5`, rider to 7; waiting 3→8 and 9→2 | `[7, 9, 2, 3, 8]` |
| Idle at 5; request 3→8 | `[3, 8]` |
| Doors open at 5, rider to 7; new request 5→6 | `[6, 7]` (boards immediately) |

## 4. Cost (main method, D3, annex C)

For each eligible car `e`, with `now` = request time:

```
before = arrival times of the passengers already assigned to e (current plan)
after  = arrival times with the new passenger added and the stops replanned

cost(e) = (after[new] − now) + Σ over passengers p already assigned to e and not delivered (after[p] − before[p])
```

- Arrival = doors fully open at `dst` (the `DROPOFF` time, K§12), estimated with the stop timeline of annex B
  and the car's **mean** boarding time for each entry and exit (D20).
- The first term is the new passenger's own total time (wait + ride, R4). The sum is the delay imposed on the
  others. Together they are the increase of the total time of all known passengers.
- **Grouping** (R28) follows from the cost: a passenger whose stops are already planned adds only boarding time,
  so cars already going to the same or adjacent floors are cheap.
- Lowest cost wins; equal cost: first car in configuration order (D16).

## 5. Capacity filter (D17, D18)

Capacity is `min(max_persons, floor(max_weight_kg / 75))` (D18). For each car, the planner's stop list with the
new passenger is replayed and the load counted at every stop (design §2.6). A car whose load would exceed its
capacity at any stop is not a candidate. If **no** eligible car passes, the method is applied to all eligible
cars and the decision is flagged `overflow` (design §2.7). The filter is the same for the three methods.

Because loads do not depend on random durations, a car can arrive full only when every possible car was
saturated (or with a simulator that orders stops differently). The refused passenger then sends a new request
`<id>-retry<n>` when the full car leaves; time is still counted from the first call (D8, R54).

## 6. Baselines (D22)

- **Round robin**: `last` = configuration index of the last committed car (initially −1). Pick the first
  candidate with index > `last`, otherwise the first candidate (design §2.8).
- **Nearest**: distance = `|p − src|`, where `p` is the first floor where the car can still stop (anchor, §3).
  Smallest distance wins; tie: configuration order.

## 7. Why FCFS and SCAN are not alternatives here

FCFS (first come, first served) and SCAN (sweep up, then down) decide the **order of the stops of one car**.
They do not choose **which car** serves a call, which is the decision of this problem (`x_i`, `problem.md` §3).
Our stop order is itself a SCAN variant (D7), and destination dispatch with grouping corresponds to the third
strategy of the statement's illustration. FCFS and SCAN are therefore explained here, not raced against the
allocation methods (D12).

## 8. Worked example (golden values, design §2.15)

Configuration: the contract example ([`contract/example.config.json`](contract/example.config.json)), boarding
time fixed at its mean (`std = 0`).
- E1: floors −2..20, starts at 0, door open 2.0 s, close 2.5 s, 0.8 floors/s, 0.3 floors/s², boarding 1.2 s.
- E2: floors 0 and 10..20, starts at 10, door open 1.8 s, close 2.2 s, 1.2 floors/s, 0.4 floors/s², boarding 1.0 s.

Travel times (design §2.2): E1 `T(7) = 11.417 s`, `T(12) = 17.667 s`; E2 `T(10) = 11.333 s`, `T(12) = 13.000 s`.

**R1 = (3.10 s, 0 → 7).** Only E1 serves floor 7, so it is the only eligible car.

| Step | Time (s) |
|---|---|
| Call | 3.100 |
| Doors open at 0 (+2.0): PICKUP | 5.100 |
| Boarding 1.2, closing 2.5: departure | 8.800 |
| 7 floors (+11.417), doors open (+2.0): DROPOFF | 22.217 |

Cost = 22.217 − 3.100 = **19.117 s** (19117 ms).

**R2 = (9.85 s, 0 → 12).** Both cars serve 0 and 12. E1 is moving up from 0 toward 7 with R1.

| | E1 | E2 |
|---|---|---|
| Planned queue | `[7, 0, 12]` (R1 first, then back for R2) | `[0, 12]` (idle at 10, goes down) |
| R2 doors open at 0 | 22.217 + 1.2 + 2.5 + 11.417 + 2.0 = 39.334 | 9.850 + 11.333 + 1.8 = **22.983** |
| R2 arrival at 12 | 39.334 + 1.2 + 2.5 + 17.667 + 2.0 = 62.701 | 22.983 + 1.0 + 2.2 + 13.000 + 1.8 = **40.983** |
| Own time (arrival − 9.850) | 52.851 | 31.133 |
| Delay to R1 | 0 (7 is still first) | 0 (no other passenger) |
| **Cost** | **52851 ms** | **31133 ms** |
| Distance `p → src` | 1 (E1 can still stop at floor 1) | 10 |

- `cost` picks **E2**: `ASSIGN 9.850`, `PICKUP 22.983`, `DROPOFF 40.983` (design §2.15).
- `round_robin` also picks E2 (the last committed car was E1).
- `nearest` picks E1 (distance 1 < 10): by the model, R2 would arrive at 62.701 s, a total of 52.851 s instead
  of 31.133 s. This illustrates why distance alone is a poor proxy for call-to-destination time.

These values are the golden test of [`testing.md`](testing.md) (D30); the decision object with both costs is
shown in design §7.1.

## 9. Known limits

- **Greedy, not a global optimum**: each choice is best for the passengers known at that moment; it does not
  anticipate future calls (R3) and is never revised (R56).
- **Model assumptions**: arrivals are estimated with the mean boarding time and the sweep order; actual boarding
  times differ (D20). State reports correct the model after the fact (R52), and remaining differences are
  counted (`queue_mismatches`, design §2.5 and §13).
- **Optimistic under saturation**: when every car is full (`overflow`), the estimated cost ignores refusals and
  second trips (D17).
- **Other simulators**: a simulator from another group may order stops differently; the answers remain valid
  contract `Response`s, but cost estimates become approximate (D7).
- **Fairness is not optimized**: a passenger can wait long if serving them would delay many others; this is
  reported through the 95th percentile and maximum total time (D12).
