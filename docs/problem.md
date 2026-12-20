# The optimization problem (To Do 2)

This document defines the problem of allocating an elevator when a passenger requests a destination floor
(TD2, R7). `R<n>` refers to [`requirements.md`](requirements.md), `D<n>` to [`decisions.md`](decisions.md),
`K§<n>` to the class contract [`contract/CONTRACT.md`](contract/CONTRACT.md). Exact rules are in
[`design.md`](design.md) §2; the method that solves the problem is in [`allocation.md`](allocation.md).

## 1. Setting

- A building with a set of floors `F` (integers, negative = basement, R34) and a set of cars `E` (R2).
- **Destination dispatch** (R27): a passenger enters the destination floor *before* boarding. A call is therefore
  one passenger with a known source and destination, not an up/down button (K§9, R53).
- The system answers each call with one car, immediately and for good (R3, R56).

## 2. Inputs

**Static, known before the first call** (the contract configuration, K§4-K§7, sent once, R39):

| Symbol | Meaning | Contract key |
|---|---|---|
| `F_e ⊆ F` | floors where car `e` can stop (a car may skip floors, R37) | `floors` |
| `f_e(0)` | floor of car `e` at `t = 0`, doors closed, not moving (R45) | `initial_floor` |
| `c_e` | capacity in persons: `min(max_persons, floor(max_weight_kg / 75))` (D18) | `max_persons`, `max_weight_kg` |
| `o_e`, `l_e` | door opening time, door closing time (R46) | `door_open_s`, `door_close_s` |
| `v_e`, `a_e` | maximum speed (floors/s), acceleration = deceleration (floors/s², R44) | `max_speed_floors_per_s`, `acceleration_floors_per_s2` |
| `b_e ~ N(μ_e, σ_e)`, `b ≥ min` | boarding time of **one** passenger, also used for exit (R47) | `boarding_time_s` |

Travel time over `k` floors (trapezoidal profile, R44; decisions annex A):

```
T_e(k) = 2·sqrt(k / a_e)        if k < v_e² / a_e   (the car never reaches v_e)
T_e(k) = k / v_e + v_e / a_e    otherwise
```

**Dynamic, revealed over time:**
- Requests `r_i = (t_i, s_i, d_i)`, `s_i ≠ d_i`, revealed at time `t_i` (R15, R53).
- State reports `ElevatorState` from the cars: floor, stop queue, optionally persons and load (K§8, R49-R52, D15).

## 3. Decision variables

For each request `r_i`, at time `t_i`:

```
x_i ∈ E_i = { e ∈ E : s_i ∈ F_e and d_i ∈ F_e }     (R69, R71)
```

`x_i` is the only output of the allocator (a contract `Response`, K§10). It is final (R56).

The order in which a car visits its stops is also a choice in the full problem. In this project it is **not** a
free variable: both the simulator and the algorithm apply the same sweep rule (D7, design §2.4), so that the
algorithm can predict what the car will do. The allocator chooses *which car*; the sweep rule decides *in which
order* that car serves its stops.

## 4. Objective

For passenger `i`, with the timestamps of `output.csv` (K§12, R62, R63):

```
A_i = first ASSIGN time  = t_i                       (the original call, D8)
P_i = PICKUP time        = doors fully open at s_i
D_i = last DROPOFF time  = doors fully open at d_i

wait_i  = P_i − A_i
ride_i  = D_i − P_i
total_i = D_i − A_i = wait_i + ride_i
```

**Minimize the mean total time**

```
J = (1 / N) · Σ_i total_i
```

over the `N` passengers of a run (R4, R18, D12). "Waiting time" in the statement means call-to-destination time
(R4), so the ride is included. With a fixed request list, the mean and the sum rank methods identically (D12).
Fairness (95th percentile, maximum) is reported but not optimized (D12).

If a car arrives full, the passenger gets a new request ID (R54); the clock still starts at the **first** call
(D8), so a refusal is never hidden by restarting the time.

## 5. Constraints

| Constraint | Formula / rule | Source |
|---|---|---|
| Floors served | `x_i ∈ E_i` | R69, R71 |
| Capacity | number of riders in car `e` `≤ c_e` at every moment | R48, D18 |
| Precedence | `P_i < D_i`: a passenger boards at `s_i` before leaving at `d_i` in the same car | K§12 |
| Motion | between two stops `k` floors apart a car needs `T_e(k)`; a nearer stop can be added only before braking starts | R44, annex A |
| Doors | stop → `o_e` → doors open (PICKUP / DROPOFF time) → exits, then entries, `b` each → `l_e` → departure | R46, R47, D21 |
| Initial state | car `e` at `f_e(0)` at `t = 0`, doors closed | R45 |
| Online | `x_i` may depend only on requests with `t_j ≤ t_i` and on reports received before `t_i` | R3 |
| Final | `x_i` is never changed | R56 |
| Time | decisions take 0 s of simulated time | D10 |

## 6. What is known when deciding

At time `t_i` the allocator knows: the configuration, every past request and its assigned car, the last state
report of each car, and the mean boarding time `μ_e`. It does **not** know future requests (R3) or the actual
boarding times drawn by the simulator (D20). It therefore keeps its own model of every car, rebuilt from its
assignments and corrected by the state reports (R52, design §2.5).

## 7. Why the problem is hard

- **Offline** (all requests known in advance), the problem is a multi-vehicle dial-a-ride problem with release
  times, capacities and a one-dimensional route: choose a car for each passenger and a stop sequence for each
  car. Dial-a-ride problems are NP-hard in general; we do not claim a proof for this exact variant, and we do not
  solve it exactly.
- **Online**, the difficulty is information, not only computation: a decision that is best now can be poor once
  the next request arrives, and it cannot be undone (R56). No online rule can guarantee the offline optimum on
  every request sequence. Methods are therefore compared on average over many generated traffic sequences (D12),
  not proved optimal.
- The outcome also depends on random boarding times (R47), which the allocator only knows by their mean.

## 8. What our method approximates

Our allocator is **greedy**: for each new call it picks the car that adds the least total time, counting the new
passenger's own call-to-destination time **and** the delay imposed on passengers already assigned to that car
(D3, annex C):

```
cost(e) = (arrival of the new passenger − t_i)
        + Σ over passengers already assigned to e and not delivered
              (arrival with the new passenger − arrival without)

x_i = argmin over allowed e of cost(e)        (ties: first car in configuration order, D16)
```

This is the exact increase of `Σ total` for the passengers known at `t_i`, under the model's assumptions (sweep
order, mean boarding time). It is not the global optimum of `J`: it ignores future requests (R3) and never
revisits past choices (R56). Grouping passengers with the same or adjacent destinations (R28) is not a separate
rule: a shared stop adds little time, so the cost naturally favours it. Details, baselines and a worked example
are in [`allocation.md`](allocation.md).
