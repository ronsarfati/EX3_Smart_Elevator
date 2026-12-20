"""Independent tests of the allocation core (T6-T9), written by the tester.

Every expected value here was recomputed by hand from docs/design.md sections 2.2-2.8 and 2.15,
docs/decisions.md annexes A, B, C and clarifications C1-C5 (design section 13). The arithmetic is
written next to each value so that it can be checked without running the code.

Example configuration (configs/example.config.json):
  E1: floors -2..20, initial 0, v = 0.8, a = 0.3 (v*v/a = 2.1333), door open 2000, close 2500, board 1200, capacity 13
  E2: floors {0, 10..20}, initial 10, v = 1.2, a = 0.4 (v*v/a = 3.6), door open 1800, close 2200, board 1000, capacity 20
"""

from __future__ import annotations

import io
import json
import random
import unittest
from typing import Any

from elevator.core.allocators import (
    CostAllocator,
    FleetAllocator,
    NearestAllocator,
    RoundRobinAllocator,
    make_allocator,
)
from elevator.core.car_model import CarEvaluation, CarModel, ModelPhase
from elevator.core.fleet import FleetModel
from elevator.core.motion import MotionTable
from elevator.core.planner import Anchor, AnchorResolver, MotionState, Plan, PlanPassenger, StopPlanner
from elevator.core.recording import RecordingAllocator
from elevator.core.timeline import TimelineEstimator
from elevator.domain.config import BuildingConfig, FloorSet
from elevator.domain.messages import Request
from elevator.errors import ElevatorError, NoEligibleCarError, NotConfiguredError, PlanningError, UnknownElevatorError
from elevator.files.message_log import MessageLog
from tests.unit.core_fixtures import (
    R1,
    R1_DEPARTURE,
    R1_DOORS_OPEN_AT_0,
    R1_DOORS_OPEN_AT_7,
    R1_IDLE_AT_7,
    R2,
    config_with,
    example_config,
    example_raw,
    make_car,
    request,
    state,
)

E1_SPEC = example_config().elevators[0]
E2_SPEC = example_config().elevators[1]


def e1_table() -> MotionTable:
    return MotionTable(800, 300, 22)


def e2_table() -> MotionTable:
    return MotionTable(1200, 400, 20)


def pp(pid: str, src: int, dst: int, seq: int) -> PlanPassenger:
    return PlanPassenger(pid=pid, src=src, dst=dst, seq=seq)


def stops_of(plan: Plan) -> list[tuple[int, tuple[str, ...], tuple[str, ...]]]:
    return [(s.floor, s.exits, s.boards) for s in plan.stops]


def is_int(value: Any) -> bool:
    """Strict integer: ``bool`` and ``float`` are rejected (D16: no float in compared fields)."""
    return type(value) is int


# ======================================================================================
# 2.2 Motion table
# ======================================================================================


class MotionTableHandValuesTest(unittest.TestCase):
    """Covers design 2.2, annex A table, D16 (hand-computed values)."""

    def test_e1_values(self) -> None:
        """Covers 2.2 check values and extra E1 values (v = 0.8, a = 0.3, v*v/a = 2.1333)."""
        t = e1_table()
        expected_travel = {
            0: 0,
            1: 3651,  # k < 2.133: 2*sqrt(1/0.3) = 2*1.825742 = 3.651484
            2: 5164,  # 2*sqrt(2/0.3) = 2*2.581989 = 5.163978
            3: 6417,  # k >= 2.133: 3/0.8 + 0.8/0.3 = 3.75 + 2.666667
            7: 11417,  # 8.75 + 2.666667 (design 2.2 and annex B)
            12: 17667,  # 15 + 2.666667 (design 2.2)
            22: 30167,  # 27.5 + 2.666667 (full span -2..20)
        }
        expected_brake = {0: 0, 1: 1826, 2: 2582, 3: 3750, 7: 8750, 12: 15000, 22: 27500}
        for k, v in expected_travel.items():
            self.assertEqual(t.travel_ms(k), v, f"travel_ms[{k}]")
        for k, v in expected_brake.items():
            self.assertEqual(t.brake_ms(k), v, f"brake_ms[{k}]")

    def test_e2_values(self) -> None:
        """Covers 2.2 check values for E2 (v = 1.2, a = 0.4, v*v/a = 3.6)."""
        t = e2_table()
        expected_travel = {
            1: 3162,  # 2*sqrt(2.5) = 3.162278
            3: 5477,  # 2*sqrt(7.5) = 5.477226
            4: 6333,  # 4/1.2 + 3 = 6.333333
            10: 11333,  # 8.333333 + 3 (design 2.2)
            12: 13000,  # 10 + 3 (design 2.2)
            20: 19667,  # 16.666667 + 3
        }
        expected_brake = {1: 1581, 3: 2739, 4: 3333, 10: 8333, 11: 9167, 12: 10000}
        for k, v in expected_travel.items():
            self.assertEqual(t.travel_ms(k), v, f"travel_ms[{k}]")
        for k, v in expected_brake.items():
            self.assertEqual(t.brake_ms(k), v, f"brake_ms[{k}]")

    def test_boundary_k_equals_vv_over_a_uses_trapezoid(self) -> None:
        """Covers 2.2 'otherwise' branch at k == v*v/a exactly (v = 1, a = 0.5, v*v/a = 2.0)."""
        t = MotionTable(1000, 500, 3)
        self.assertEqual(t.travel_ms(2), 4000)  # 2/1 + 1/0.5
        self.assertEqual(t.brake_ms(2), 2000)  # 2/1
        self.assertEqual(t.travel_ms(1), 2828)  # triangular: 2*sqrt(1/0.5) = 2.828427
        self.assertEqual(t.brake_ms(1), 1414)

    def test_tables_of_fleet_match_wire_and_are_ints(self) -> None:
        """Covers 7.1 'tables' (integers only, span per car)."""
        tables = FleetModel(example_config()).tables()
        self.assertEqual([t["elevator_id"] for t in tables], ["E1", "E2"])
        self.assertEqual(len(tables[0]["travel_ms"]), 23)  # span 22 -> k = 0..22
        self.assertEqual(len(tables[1]["travel_ms"]), 21)  # E2 floors 0..20 -> span 20
        for t in tables:
            for key in ("travel_ms", "brake_ms"):
                self.assertTrue(all(is_int(x) for x in t[key]))

    def test_monotone_random_params(self) -> None:
        """Covers 5.4 invariant 'non-decreasing in k', brake <= travel (fixed seed)."""
        rng = random.Random(7)
        for _ in range(200):
            t = MotionTable(rng.randint(1, 5000), rng.randint(1, 5000), rng.randint(0, 200))
            for k in range(1, t.span + 1):
                self.assertLessEqual(t.travel_ms(k - 1), t.travel_ms(k))
                self.assertLessEqual(t.brake_ms(k - 1), t.brake_ms(k))
                self.assertLessEqual(t.brake_ms(k), t.travel_ms(k))

    def test_invalid_inputs(self) -> None:
        """Covers D16 (speed/accel < 0.001 rejected) and 5.4 (ValueError outside 0..span)."""
        with self.assertRaises(ValueError):
            MotionTable(0, 300, 5)
        with self.assertRaises(ValueError):
            MotionTable(800, 0, 5)
        t = MotionTable(800, 300, 5)
        for k in (-1, 6):
            with self.assertRaises(ValueError):
                t.travel_ms(k)
            with self.assertRaises(ValueError):
                t.brake_ms(k)
        self.assertEqual(MotionTable(800, 300, 0).to_wire(), {"travel_ms": [0], "brake_ms": [0]})


# ======================================================================================
# 2.3 Anchor
# ======================================================================================


class AnchorBoundaryTest(unittest.TestCase):
    """Covers design 2.3 rules 1 and 2, C2, C4; exact boundaries of brake_ms / travel_ms."""

    E1_FLOORS = FloorSet(tuple(range(-2, 21)))
    E2_FLOORS = FloorSet((0,) + tuple(range(10, 21)))

    def resolve(self, state: MotionState, now: int, table: MotionTable, floors: FloorSet,
                ref: tuple[int, ...] = (), newcomer: PlanPassenger | None = None) -> Anchor:
        return AnchorResolver.resolve(state, now, table, floors, ref, newcomer)

    def test_e1_up_exact_brake_boundaries(self) -> None:
        """E1 moving 0 -> 7 from t0 = 1000: brake[1] = 1826, brake[2] = 2582, brake[7] = 8750, travel[7] = 11417."""
        t, f = e1_table(), self.E1_FLOORS
        st = MotionState.moving_from(0, 1000, 7)
        self.assertEqual(self.resolve(st, 1000, t, f), Anchor(1, 1, False))  # e = 0
        self.assertEqual(self.resolve(st, 1000 + 1826, t, f), Anchor(1, 1, False))  # e == brake[1]
        self.assertEqual(self.resolve(st, 1000 + 1827, t, f), Anchor(2, 1, False))
        self.assertEqual(self.resolve(st, 1000 + 2582, t, f), Anchor(2, 1, False))  # e == brake[2]
        self.assertEqual(self.resolve(st, 1000 + 2583, t, f), Anchor(3, 1, False))
        self.assertEqual(self.resolve(st, 1000 + 8750, t, f), Anchor(7, 1, False))  # e == brake[K]: not forced
        self.assertEqual(self.resolve(st, 1000 + 8751, t, f), Anchor(7, 1, True))  # braking begun [C2]
        self.assertEqual(self.resolve(st, 1000 + 11416, t, f), Anchor(7, 1, True))  # travel - 1: forced

    def test_e1_arrived_exactly_at_travel_is_stopped_with_rule_2(self) -> None:
        """[C2] e == travel[K]: stopped at target; d from reference queue / newcomer / +1 [C4]."""
        t, f = e1_table(), self.E1_FLOORS
        st = MotionState.moving_from(0, 1000, 7)
        now = 1000 + 11417
        self.assertEqual(self.resolve(st, now, t, f), Anchor(7, 1, True))  # C4 default +1
        self.assertEqual(self.resolve(st, now, t, f, ref=(7, 3)), Anchor(7, -1, True))
        self.assertEqual(self.resolve(st, now, t, f, newcomer=pp("n", 2, 9, 0)), Anchor(7, -1, True))
        self.assertEqual(self.resolve(st, now, t, f, newcomer=pp("n", 7, 9, 0)), Anchor(7, 1, True))
        self.assertEqual(self.resolve(st, now, t, f, newcomer=pp("n", 7, -2, 0)), Anchor(7, -1, True))

    def test_e1_down_direction(self) -> None:
        """Moving 20 -> -2 (whole span, K = 22) from t0 = 0: p = 19 at e = 0, -1 direction."""
        t, f = e1_table(), self.E1_FLOORS
        st = MotionState.moving_from(20, 0, -2)
        self.assertEqual(self.resolve(st, 0, t, f), Anchor(19, -1, False))
        self.assertEqual(self.resolve(st, 27500, t, f), Anchor(-2, -1, False))  # e == brake[22]
        self.assertEqual(self.resolve(st, 27501, t, f), Anchor(-2, -1, True))
        self.assertEqual(self.resolve(st, 30167, t, f, ref=(-2, 5)), Anchor(-2, 1, True))

    def test_e2_skips_floors_it_does_not_serve(self) -> None:
        """E2 moving 0 -> 12: floors 1..9 not served; brake[10] = 8333, brake[11] = 9167, brake[12] = 10000."""
        t, f = e2_table(), self.E2_FLOORS
        st = MotionState.moving_from(0, 0, 12)
        self.assertEqual(self.resolve(st, 0, t, f), Anchor(10, 1, False))
        self.assertEqual(self.resolve(st, 8333, t, f), Anchor(10, 1, False))
        self.assertEqual(self.resolve(st, 8334, t, f), Anchor(11, 1, False))
        self.assertEqual(self.resolve(st, 9168, t, f), Anchor(12, 1, False))
        self.assertEqual(self.resolve(st, 10000, t, f), Anchor(12, 1, False))
        self.assertEqual(self.resolve(st, 10001, t, f), Anchor(12, 1, True))
        self.assertEqual(self.resolve(st, 13000, t, f), Anchor(12, 1, True))  # travel[12]: stopped, C4 +1
        # Moving down 10 -> 0: only floor 0 is served below 10.
        down = MotionState.moving_from(10, 0, 0)
        self.assertEqual(self.resolve(down, 0, t, f), Anchor(0, -1, False))
        self.assertEqual(self.resolve(down, 8334, t, f), Anchor(0, -1, True))

    def test_stopped_reference_queue_skips_own_floor(self) -> None:
        """Rule 2: first floor of reference queue different from f; newcomer ignored when ref has one."""
        t, f = e1_table(), self.E1_FLOORS
        st = MotionState.stopped(5)
        self.assertEqual(self.resolve(st, 0, t, f, ref=(5, 5, 2), newcomer=pp("n", 9, 12, 0)), Anchor(5, -1, True))
        self.assertEqual(self.resolve(st, 0, t, f, ref=(5,), newcomer=pp("n", 9, 12, 0)), Anchor(5, 1, True))
        self.assertEqual(self.resolve(st, 0, t, f, ref=(5,)), Anchor(5, 1, True))  # C4

    def test_value_objects_reject_invalid(self) -> None:
        """5.4 invariants: moving target != floor, direction != 0, src != dst."""
        with self.assertRaises(ValueError):
            MotionState.moving_from(3, 0, 3)
        with self.assertRaises(ValueError):
            Anchor(3, 0, True)
        with self.assertRaises(ValueError):
            PlanPassenger("x", 4, 4, 0)


# ======================================================================================
# 2.4 Stop planner
# ======================================================================================


class StopPlannerExtraTest(unittest.TestCase):
    """Covers design 2.4, annex A, C1, D7."""

    def test_annex_a_four_examples(self) -> None:
        """Annex A table, recomputed independently."""
        # 1. up, p=5, rider to 7; waiting 3->8 and 9->2
        plan = StopPlanner.plan(Anchor(5, 1, False), [pp("r", 0, 7, 0)], [pp("a", 3, 8, 1), pp("b", 9, 2, 2)])
        self.assertEqual(plan.queue(), [7, 9, 2, 3, 8])
        # 2. up, p=5, rider to 9; waiting 9->2, 9->12, 4->10
        plan = StopPlanner.plan(Anchor(5, 1, False), [pp("r", 0, 9, 0)],
                                [pp("a", 9, 2, 1), pp("b", 9, 12, 2), pp("c", 4, 10, 3)])
        self.assertEqual(plan.queue(), [9, 12, 2, 4, 10])
        self.assertEqual(plan.stops[0], self._stop(9, ("r",), ("a", "b")))
        # 3. idle at 5; request 3->8 (d = sign(3 - 5) = -1)
        plan = StopPlanner.plan(Anchor(5, -1, True), [], [pp("a", 3, 8, 0)])
        self.assertEqual(plan.queue(), [3, 8])
        # 4. doors open at 5, rider to 7; new request 5->6 boards immediately -> riders 7 and 6
        plan = StopPlanner.plan(Anchor(5, 1, True), [pp("r", 0, 7, 0), pp("n", 5, 6, 1)], [])
        self.assertEqual(plan.queue(), [6, 7])

    @staticmethod
    def _stop(floor: int, exits: tuple[str, ...], boards: tuple[str, ...]):
        from elevator.core.planner import PlannedStop
        return PlannedStop(floor, exits, boards)

    def test_span_limits(self) -> None:
        """Stopped at -2 (d = -1), rider to 20, waiting -2->5 (C1 boards at -2) and 3->-2 -> [-2, 5, 20, 3, -2]."""
        plan = StopPlanner.plan(Anchor(-2, -1, True), [pp("r", 0, 20, 0)], [pp("w1", -2, 5, 1), pp("w2", 3, -2, 2)])
        self.assertEqual(stops_of(plan), [(-2, (), ("w1",)), (5, ("w1",), ()), (20, ("r",), ()),
                                          (3, (), ("w2",)), (-2, ("w2",), ())])
        # Stopped at 20 going up (d = +1): nothing above, everything in pass 2.
        plan = StopPlanner.plan(Anchor(20, 1, True), [pp("r", 0, -2, 0)], [pp("w", 20, 19, 1)])
        self.assertEqual(stops_of(plan), [(20, (), ("w",)), (19, ("w",), ()), (-2, ("r",), ())])

    def test_same_floor_opposite_directions_stopped(self) -> None:
        """Stopped at 5, d = +1: A 5->8, B 5->2, C 5->9 all board at 5 (C1) -> [5, 8, 9, 2]."""
        waiting = [pp("A", 5, 8, 0), pp("B", 5, 2, 1), pp("C", 5, 9, 2)]
        plan = StopPlanner.plan(Anchor(5, 1, True), [], waiting)
        self.assertEqual(stops_of(plan), [(5, (), ("A", "B", "C")), (8, ("A",), ()), (9, ("C",), ()), (2, ("B",), ())])

    def test_same_floor_opposite_directions_behind_moving_car(self) -> None:
        """Moving up, p = 5: A 3->8, B 3->1 both behind. Pass 2 (down) stops at 3 and everyone boards there
        (annex A step 2), then 1, then pass 3 up to 8 -> [3, 1, 8]."""
        plan = StopPlanner.plan(Anchor(5, 1, False), [], [pp("A", 3, 8, 0), pp("B", 3, 1, 1)])
        self.assertEqual(stops_of(plan), [(3, (), ("A", "B")), (1, ("B",), ()), (8, ("A",), ())])

    def test_moving_car_with_minus_d_passenger_at_p(self) -> None:
        """Moving up, p = 3 (not stopped), rider to 5; waiting 3->1. Without C1 (car not stopped),
        3 is not a pass-1 floor -> [5, 3, 1]. With stopped = True (C2 forced stop / C1) -> [3, 5, 1]."""
        riders, waiting = [pp("r", 0, 5, 0)], [pp("w", 3, 1, 1)]
        self.assertEqual(StopPlanner.plan(Anchor(3, 1, False), riders, waiting).queue(), [5, 3, 1])
        self.assertEqual(StopPlanner.plan(Anchor(3, 1, True), riders, waiting).queue(), [3, 5, 1])

    def test_minus_d_passenger_boards_at_a_pass1_stop(self) -> None:
        """Moving up, p = 2, rider to 4; waiting 4->0: boards at 4 in pass 1 (everyone boards) -> [4, 0]."""
        plan = StopPlanner.plan(Anchor(2, 1, False), [pp("r", 0, 4, 0)], [pp("w", 4, 0, 1)])
        self.assertEqual(stops_of(plan), [(4, ("r",), ("w",)), (0, ("w",), ())])

    def test_exits_and_boards_in_seq_order_and_input_not_mutated(self) -> None:
        """Seq order regardless of input order; planner is pure (inputs untouched)."""
        riders = [pp("r2", 0, 6, 5), pp("r1", 0, 6, 1)]
        waiting = [pp("w9", 6, 9, 9), pp("w3", 6, 8, 3)]
        r_copy, w_copy = list(riders), list(waiting)
        plan = StopPlanner.plan(Anchor(1, 1, False), riders, waiting)
        self.assertEqual(stops_of(plan), [(6, ("r1", "r2"), ("w3", "w9")), (8, ("w3",), ()), (9, ("w9",), ())])
        self.assertEqual((riders, waiting), (r_copy, w_copy))

    def test_empty_inputs_give_empty_plan(self) -> None:
        self.assertEqual(StopPlanner.plan(Anchor(0, 1, True), [], []), Plan.EMPTY)
        self.assertEqual(Plan.EMPTY.queue(), [])

    def test_random_plans_serve_everyone_src_before_dst(self) -> None:
        """Annex A result: every src before its dst, each passenger served once, no PlanningError (seed 11)."""
        rng = random.Random(11)
        for _ in range(2000):
            lo, hi = -2, 20
            p = rng.randint(lo, hi)
            anchor = Anchor(p, rng.choice((1, -1)), rng.random() < 0.5)
            seq = 0
            riders, waiting = [], []
            for _ in range(rng.randint(0, 5)):
                dst = rng.randint(lo, hi)
                riders.append(pp(f"r{seq}", dst + 1 if dst < hi else dst - 1, dst, seq)); seq += 1
            for _ in range(rng.randint(0, 6)):
                src = rng.randint(lo, hi)
                dst = rng.choice([f for f in range(lo, hi + 1) if f != src])
                waiting.append(pp(f"w{seq}", src, dst, seq)); seq += 1
            plan = StopPlanner.plan(anchor, riders, waiting)
            exit_at = {pid: i for i, s in enumerate(plan.stops) for pid in s.exits}
            board_at = {pid: i for i, s in enumerate(plan.stops) for pid in s.boards}
            self.assertEqual(set(exit_at), {r.pid for r in riders} | {w.pid for w in waiting})
            self.assertEqual(set(board_at), {w.pid for w in waiting})
            exits_total = sum(len(s.exits) for s in plan.stops)
            self.assertEqual(exits_total, len(riders) + len(waiting))  # nobody exits twice
            for w in waiting:
                self.assertLess(board_at[w.pid], exit_at[w.pid])
                self.assertEqual(plan.stops[board_at[w.pid]].floor, w.src)
                self.assertEqual(plan.stops[exit_at[w.pid]].floor, w.dst)
            for s in plan.stops:
                self.assertTrue(s.exits or s.boards, "a planned stop with nothing to do")


# ======================================================================================
# 2.5 - 2.7 CarModel and timeline
# ======================================================================================


def golden_e1_after_departure() -> CarModel:
    """E1 with R1 committed and the two first state reports of annex B applied."""
    car = make_car(E1_SPEC)
    car.assign(R1, 0)
    car.apply_state(R1_DOORS_OPEN_AT_0)
    car.apply_state(R1_DEPARTURE)
    return car


class CarModelGoldenTest(unittest.TestCase):
    """Covers design 2.15 golden values (D30), 2.5, 2.6, 2.7, annex B, annex C."""

    def test_r1_on_e1(self) -> None:
        """R1 at 3100, 0 -> 7, E1 idle at 0: open at 5100 (3100 + 2000), board 1200, close 2500, travel[7] 11417,
        open 2000 -> 22217; cost 22217 - 3100 = 19117."""
        car = make_car(E1_SPEC)
        ev = car.evaluate(R1, 0)
        self.assertEqual(ev, CarEvaluation("E1", True, True, 19117, 0, 22217, (0, 7)))
        self.assertEqual(car.phase, ModelPhase.IDLE)  # evaluate is pure
        car.assign(R1, 0)
        self.assertEqual(car.phase, ModelPhase.OPENING)
        self.assertEqual(car.t_open_ms, 5100)
        tl = TimelineEstimator.estimate(car, car.plan, 3100)
        self.assertEqual(tl.pickup_ms, {"R1": 5100})
        self.assertEqual(tl.dropoff_ms, {"R1": 22217})
        self.assertEqual(tl.stop_open_ms, (5100, 22217))

    def test_r1_not_eligible_on_e2(self) -> None:
        self.assertEqual(make_car(E2_SPEC).evaluate(R1, 0), CarEvaluation.not_eligible("E2"))

    def test_r1_state_reports_keep_model_in_sync(self) -> None:
        """Annex B: four reports for R1 give no mismatch; final model idle at 7 with nobody."""
        car = make_car(E1_SPEC)
        car.assign(R1, 0)
        car.apply_state(R1_DOORS_OPEN_AT_0)
        self.assertEqual((car.phase, car.t_open_ms, car.exchange_end_ms), (ModelPhase.AT_FLOOR, 5100, 6300))
        self.assertEqual([p.pid for p in car.riders], ["R1"])
        car.apply_state(R1_DEPARTURE)
        self.assertEqual((car.phase, car.floor, car.t0_ms, car.target), (ModelPhase.MOVING, 0, 8800, 7))
        car.apply_state(R1_DOORS_OPEN_AT_7)
        self.assertEqual(car.riders, ())
        car.apply_state(R1_IDLE_AT_7)
        self.assertEqual((car.phase, car.floor, car.t0_ms), (ModelPhase.IDLE, 7, 25917))
        self.assertEqual((car.queue_mismatches, car.persons_mismatches), (0, 0))

    def test_r2_on_e1(self) -> None:
        """R2 at 9850, 0 -> 12. E1 moving 0 -> 7 since 8800: e = 1050 <= brake[1] = 1826 -> p = 1 (distance 1).
        Before: R1 at 8800 + 11417 + 2000 = 22217. After: queue [7, 0, 12]; 7 at 22217, dep 22217+1200+2500
        = 25917; 0 at 25917+11417+2000 = 39334; dep 39334+1200+2500 = 43034; 12 at 43034+17667+2000 = 62701.
        Cost = 62701 - 9850 + (22217 - 22217) = 52851."""
        car = golden_e1_after_departure()
        self.assertEqual(car.first_reachable_floor(9850), 1)
        self.assertEqual(car.evaluate(R2, 1), CarEvaluation("E1", True, True, 52851, 1, 62701, (7, 0, 12)))

    def test_r2_on_e2(self) -> None:
        """E2 idle at 10: d = sign(0 - 10) = -1; pass 1 empty, pass 2 [0, 12]. Departs at 9850, open at 0:
        9850 + travel[10] 11333 + 1800 = 22983; dep 22983 + 1000 + 2200 = 26183; 12 at 26183 + 13000 + 1800 = 40983.
        Cost 40983 - 9850 = 31133; distance |10 - 0| = 10."""
        car = make_car(E2_SPEC)
        self.assertEqual(car.evaluate(R2, 1), CarEvaluation("E2", True, True, 31133, 10, 40983, (0, 12)))
        car.assign(R2, 1)
        self.assertEqual((car.phase, car.floor, car.t0_ms, car.target), (ModelPhase.MOVING, 10, 9850, 0))
        tl = TimelineEstimator.estimate(car, car.plan, 9850)
        self.assertEqual((tl.pickup_ms, tl.dropoff_ms), ({"R2": 22983}, {"R2": 40983}))


class CarModelPhaseTest(unittest.TestCase):
    """Covers design 2.5 assign rules 1-2, C3, D21, C2, D17; 2.6 start cases."""

    def test_assign_while_opening_same_floor(self) -> None:
        """OPENING at 0 (t_open 5100): newcomer 0 -> 3 at 4000 waits, phase unchanged, boards at 5100 with R1.
        Timeline: 0 at max(5100, 4000) = 5100; dep 5100 + 2*1200 + 2500 = 10000; 3 at 10000 + 6417 + 2000 = 18417;
        dep 18417 + 1200 + 2500 = 22117; 7 at 22117 + travel[4] (4/0.8 + 2.6667 = 7667) + 2000 = 31784."""
        car = make_car(E1_SPEC)
        car.assign(R1, 0)
        n = request("N", 4000, 0, 3)
        ev = car.evaluate(n, 1)
        # R1 before: 22217; after: 31784 -> delay 9567. Newcomer: 18417 - 4000 = 14417. Total 23984.
        self.assertEqual((ev.arrival_ms, ev.cost_ms, ev.queue), (18417, 23984, (0, 3, 7)))
        car.assign(n, 1)
        self.assertEqual((car.phase, car.t_open_ms), (ModelPhase.OPENING, 5100))
        self.assertEqual(stops_of(car.plan)[0], (0, (), ("R1", "N")))

    def test_assign_while_opening_other_floor(self) -> None:
        """OPENING at 0: newcomer 5 -> 9 at 4000. Start case 'OPENING, first stop == f' (R1 boards at 0)."""
        car = make_car(E1_SPEC)
        car.assign(R1, 0)
        car.assign(request("N", 4000, 5, 9), 1)
        self.assertEqual(car.plan.queue(), [0, 5, 7, 9])
        self.assertEqual(car.phase, ModelPhase.OPENING)

    def test_opening_departure_start_formula(self) -> None:
        """2.6 'OPENING at f, first stop != f': dep = max(t_open + door_close, now). Not reachable through the
        public API (C1 keeps f first), so a read-only stand-in car is used. OPENING at 0, t_open 5100, rider to 3:
        now 4000 -> dep max(7600, 4000) = 7600 -> 3 at 7600 + 6417 + 2000 = 16017; now 9000 -> 17417."""
        from types import SimpleNamespace
        rider = pp("r", 0, 3, 0)
        fake = SimpleNamespace(spec=E1_SPEC, table=e1_table(), riders=(rider,), phase=ModelPhase.OPENING,
                               floor=0, t_open_ms=5100, exchange_end_ms=0, t0_ms=0, target=0)
        plan = StopPlanner.plan(Anchor(0, 1, True), [rider], [])
        self.assertEqual(TimelineEstimator.estimate(fake, plan, 4000).dropoff_ms, {"r": 16017})
        self.assertEqual(TimelineEstimator.estimate(fake, plan, 9000).dropoff_ms, {"r": 17417})

    def test_at_floor_newcomer_boards_now(self) -> None:
        """Rule 1 (D21): AT_FLOOR at 0, exchange_end 6300; newcomer 0 -> 3 at 6000 boards now, exchange_end 7500.
        Plan from stopped at 0 (ref [7] -> d = +1): [3, 7]. Timeline AT_FLOOR first != f:
        dep = max(7500 + 2500, 6000) = 10000; 3 at 10000 + 6417 + 2000 = 18417; dep 18417 + 1200 + 2500 = 22117;
        7 at 22117 + 7667 + 2000 = 31784. Before R1: dep 6300 + 2500 = 8800 -> 22217. Cost 12417 + 9567 = 21984."""
        car = make_car(E1_SPEC)
        car.assign(R1, 0)
        car.apply_state(R1_DOORS_OPEN_AT_0)
        n = request("N", 6000, 0, 3)
        self.assertEqual(car.evaluate(n, 1), CarEvaluation("E1", True, True, 21984, 0, 18417, (3, 7)))
        car.assign(n, 1)
        self.assertEqual((car.phase, car.exchange_end_ms), (ModelPhase.AT_FLOOR, 7500))
        self.assertEqual([p.pid for p in car.riders], ["R1", "N"])
        self.assertEqual(car.waiting, ())
        tl = TimelineEstimator.estimate(car, car.plan, 6000)
        self.assertNotIn("N", tl.pickup_ms)  # boarded now: caller records pickup = now (2.6)

    def test_at_floor_after_exchange_end_reopens(self) -> None:
        """C3/D21: AT_FLOOR at 0, exchange ended at 6300; newcomer 0 -> 3 at 7000 -> OPENING, t_open 9000.
        Plan stopped at 0, d = +1 (ref [7]): [0, 3, 7]. Timeline after (OPENING at 0): 0 at max(9000, 7000) = 9000;
        dep 9000 + 1200 + 2500 = 12700; 3 at 12700 + 6417 + 2000 = 21117; dep 24817; 7 at 24817 + 7667 + 2000 = 34484.
        Before: AT_FLOOR first != f: dep = max(6300 + 2500, 7000) = 8800 -> R1 at 22217.
        Cost = (21117 - 7000) + (34484 - 22217) = 14117 + 12267 = 26384."""
        car = make_car(E1_SPEC)
        car.assign(R1, 0)
        car.apply_state(R1_DOORS_OPEN_AT_0)
        n = request("N", 7000, 0, 3)
        self.assertEqual(car.evaluate(n, 1), CarEvaluation("E1", True, True, 26384, 0, 21117, (0, 3, 7)))
        car.assign(n, 1)
        self.assertEqual((car.phase, car.t_open_ms), (ModelPhase.OPENING, 9000))

    def test_at_floor_exactly_at_exchange_end_reopens(self) -> None:
        """Rule 1 needs now < exchange_end: at now == 6300 the doors are closing -> reopen."""
        car = make_car(E1_SPEC)
        car.assign(R1, 0)
        car.apply_state(R1_DOORS_OPEN_AT_0)
        car.assign(request("N", 6300, 0, 3), 1)
        self.assertEqual((car.phase, car.t_open_ms), (ModelPhase.OPENING, 8300))

    def test_at_floor_full_does_not_reopen_and_overflows(self) -> None:
        """D21 'a full car does not reopen'; D17: plan exceeds capacity -> capacity_ok False.
        Car capacity 1: R1 rides; newcomer 0 -> 3 at 6000 (doors open but full) stays waiting, phase AT_FLOOR."""
        cfg = config_with([{"id": "S", "max_persons": 1}])
        car = make_car(cfg.elevators[0])
        car.assign(R1, 0)
        car.apply_state(R1_DOORS_OPEN_AT_0)
        n = request("N", 6000, 0, 3)
        ev = car.evaluate(n, 1)
        self.assertFalse(ev.capacity_ok)
        car.assign(n, 1)
        self.assertEqual((car.phase, car.exchange_end_ms), (ModelPhase.AT_FLOOR, 6300))
        self.assertEqual([p.pid for p in car.waiting], ["N"])
        self.assertEqual(car.plan.queue()[0], 0)  # C1: N still planned at 0

    def test_moving_after_arrival_time_c2(self) -> None:
        """C2: E1 moving 0 -> 7 since 8800, arrived at 8800 + 11417 = 20217. Request 7 -> 3 at 21000 (no report yet):
        anchor stopped at 7, d: ref [7] has no other floor, newcomer src == 7 -> d = sign(3 - 7) = -1.
        Plan [7 (R1 exits, N boards), 3]. Timeline MOVING: 7 at max(8800 + 11417 + 2000, 21000) = 22217;
        dep 22217 + 2*1200 + 2500 = 27117; 3 at 27117 + travel[4] 7667 + 2000 = 36784.
        Before: R1 at 22217; after R1 at 22217 -> cost = 36784 - 21000 = 15784; distance |7 - 7| = 0."""
        car = golden_e1_after_departure()
        n = request("N", 21000, 7, 3)
        self.assertEqual(car.first_reachable_floor(21000), 7)
        self.assertEqual(car.evaluate(n, 1), CarEvaluation("E1", True, True, 15784, 0, 36784, (7, 3)))
        car.assign(n, 1)
        self.assertEqual((car.phase, car.target), (ModelPhase.MOVING, 7))

    def test_moving_long_after_arrival_uses_now(self) -> None:
        """Annex B 'never assume an unreported event': MOVING start D = max(..., now). Request 7 -> 3 at 40000:
        7 at max(22217, 40000) = 40000; dep 40000 + 2400 + 2500 = 44900; 3 at 44900 + 7667 + 2000 = 54567.
        R1 before at max(22217, 40000) = 40000, after 40000 -> cost 14567."""
        car = golden_e1_after_departure()
        ev = car.evaluate(request("N", 40000, 7, 3), 1)
        self.assertEqual((ev.arrival_ms, ev.cost_ms), (54567, 14567))

    def test_moving_nearer_stop_retargets(self) -> None:
        """2.5 MOVING and first stop != target -> target = first stop. E1 moving 0 -> 7 since 8800; request 3 -> 5
        at 9000 (e = 200, p = 1): plan [3, 5, 7], target 3. Timeline: 3 at 8800 + 6417 + 2000 = 17217."""
        car = golden_e1_after_departure()
        n = request("N", 9000, 3, 5)
        ev = car.evaluate(n, 1)
        self.assertEqual(ev.queue, (3, 5, 7))
        # dep 17217 + 1200 + 2500 = 20917; 5 at 20917 + 5164 + 2000 = 28081; dep 28081+3700 = 31781;
        # 7 at 31781 + 5164 + 2000 = 38945. Cost = (28081 - 9000) + (38945 - 22217) = 19081 + 16728 = 35809.
        self.assertEqual((ev.arrival_ms, ev.cost_ms), (28081, 35809))
        car.assign(n, 1)
        self.assertEqual((car.target, car.floor, car.t0_ms), (3, 0, 8800))

    def test_moving_braking_cannot_retarget(self) -> None:
        """C2 forced stop: at e = 8751 > brake[7] the car must stop at 7 first; request 3 -> 5 goes after."""
        car = golden_e1_after_departure()
        n = request("N", 8800 + 8751, 3, 5)
        self.assertEqual(car.evaluate(n, 1).queue, (7, 3, 5))
        car.assign(n, 1)
        self.assertEqual(car.target, 7)

    def test_evaluate_is_pure_and_copy_independent(self) -> None:
        """5.4: evaluate does not change self; copy is independent."""
        car = golden_e1_after_departure()
        before = car.snapshot()
        for i in range(3):
            car.evaluate(request(f"N{i}", 9000 + i, i, 12), 5 + i)
        self.assertEqual(car.snapshot(), before)
        clone = car.copy()
        clone.assign(request("X", 9000, 3, 5), 9)
        self.assertEqual(car.snapshot(), before)
        self.assertNotEqual(clone.snapshot(), before)

    def test_snapshot_fields_per_phase(self) -> None:
        """7.1 CAR_SNAPSHOT example value and null fields per phase."""
        car = golden_e1_after_departure()
        self.assertEqual(car.snapshot(), {
            "elevator_id": "E1", "phase": "MOVING", "floor": 0, "t0_ms": 8800, "target": 7, "t_open_ms": None,
            "exchange_end_ms": None, "queue": [7], "riders": ["R1"], "waiting": [], "queue_mismatches": 0,
            "persons_mismatches": 0})
        idle = make_car(E1_SPEC).snapshot()
        self.assertEqual((idle["phase"], idle["t0_ms"], idle["target"], idle["t_open_ms"], idle["exchange_end_ms"]),
                         ("IDLE", 0, None, None, None))

    def test_apply_state_duplicate_and_mismatch_counters(self) -> None:
        """2.5: exact duplicate ignored; wrong queue counted; wrong persons counted (never corrected)."""
        car = make_car(E1_SPEC)
        car.assign(R1, 0)
        car.apply_state(R1_DOORS_OPEN_AT_0)
        car.apply_state(R1_DOORS_OPEN_AT_0)  # duplicate
        self.assertEqual(car.exchange_end_ms, 6300)
        car.apply_state(state("E1", 8800, 0, (9,), persons=4))  # queue [9] != plan [7]; persons 4 != 1
        self.assertEqual((car.queue_mismatches, car.persons_mismatches), (1, 1))
        self.assertEqual(car.target, 9)  # the model follows the report
        self.assertEqual(len(car.riders), 1)

    def test_departure_late_waiters_board_or_forgotten_c5(self) -> None:
        """C5: capacity 2; R1 rides; A (0 -> 5) and B (0 -> 6) assigned while doors closing at 0 are planned;
        the departure report boards A only (seq order, capacity), B is forgotten."""
        cfg = config_with([{"id": "S", "max_persons": 2}])
        car = make_car(cfg.elevators[0])
        car.assign(R1, 0)
        car.apply_state(state("S", 5100, 0, (0, 7), persons=1))
        car.assign(request("A", 7000, 0, 5), 1)  # reopen (room: 1 < 2)
        self.assertEqual(car.phase, ModelPhase.OPENING)
        car.assign(request("B", 7100, 0, 6), 2)
        car.apply_state(state("S", 12000, 0, (5, 7), persons=2))  # departure without a second doors-open report
        self.assertEqual([p.pid for p in car.riders], ["R1", "A"])
        self.assertEqual(car.waiting, ())
        self.assertEqual(car.plan.queue(), [5, 7])
        self.assertEqual(car.persons_mismatches, 0)

    def test_doors_open_refuses_over_capacity(self) -> None:
        """Annex B doors-open: boards in assignment order up to capacity, forgets the others."""
        cfg = config_with([{"id": "S", "max_persons": 1}])
        car = make_car(cfg.elevators[0])
        car.assign(request("A", 1000, 0, 5), 0)
        car.assign(request("B", 1500, 0, 6), 1)
        car.apply_state(state("S", 3000, 0, (0, 5, 6), persons=1))
        self.assertEqual([p.pid for p in car.riders], ["A"])
        self.assertEqual(car.waiting, ())
        self.assertEqual(car.exchange_end_ms, 3000 + 1200)
        self.assertEqual(car.queue_mismatches, 1)  # plan [5] != [5, 6]: B forgotten (retry comes, D8)

    def test_closed_idle_report(self) -> None:
        """Closed, nothing to do: IDLE at f since t; non-empty plan counted as mismatch."""
        car = make_car(E1_SPEC)
        car.apply_state(state("E1", 5000, 0, ()))
        self.assertEqual((car.phase, car.t0_ms, car.queue_mismatches), (ModelPhase.IDLE, 5000, 0))


# ======================================================================================
# 2.7 - 2.8 Fleet and allocators
# ======================================================================================


def golden_until_r2(allocator: FleetAllocator) -> FleetAllocator:
    allocator.configure(example_config())
    allocator.commit(R1, allocator.choose(R1).elevator_id)
    allocator.on_state(R1_DOORS_OPEN_AT_0)
    allocator.on_state(R1_DEPARTURE)
    return allocator


def no_common_car_config() -> BuildingConfig:
    """A serves {0, 1, 2}, B serves {0, 10}: nobody serves 1 -> 10."""
    return config_with([{"id": "A", "floors": [0, 1, 2]}, {"id": "B", "floors": [0, 10]}])


class AllocatorExtraTest(unittest.TestCase):
    """Covers design 2.7, 2.8, D3, D17, D22, 5.4 errors, 7.1 DECISION."""

    def test_golden_r2_three_methods(self) -> None:
        """2.15: cost picks E2 (31133 < 52851); nearest picks E1 (distance 1 < 10); round robin after E1 picks E2."""
        expected = {"cost": "E2", "nearest": "E1", "round_robin": "E2"}
        for method, car in expected.items():
            allocator = golden_until_r2(make_allocator(method))
            decision = allocator.choose(R2)
            self.assertEqual(decision.elevator_id, car, method)
            self.assertFalse(decision.overflow)
            self.assertEqual([e.cost_ms for e in decision.evaluations], [52851, 31133])
            self.assertEqual([e.distance for e in decision.evaluations], [1, 10])

    def test_golden_r2_commit_e2_pickup_dropoff(self) -> None:
        """2.15: R2 on E2 -> PICKUP 22.983, DROPOFF 40.983 (estimated with the committed model)."""
        allocator = golden_until_r2(CostAllocator())
        allocator.commit(R2, allocator.choose(R2).elevator_id)
        car = allocator.fleet.car("E2")
        tl = TimelineEstimator.estimate(car, car.plan, 9850)
        self.assertEqual((tl.pickup_ms["R2"], tl.dropoff_ms["R2"]), (22983, 40983))

    def test_no_eligible_car_three_methods(self) -> None:
        """2.7: no car serves both floors -> NoEligibleCarError, for each method."""
        for method in ("cost", "nearest", "round_robin"):
            allocator = make_allocator(method)
            allocator.configure(no_common_car_config())
            with self.assertRaises(NoEligibleCarError, msg=method):
                allocator.choose(request("X", 1000, 1, 10))
            evaluations = allocator.fleet.evaluate(request("X", 1000, 1, 10))
            for e in evaluations:
                self.assertEqual(e.to_wire(), {"elevator_id": e.elevator_id, "eligible": False, "capacity_ok": False,
                                               "cost_ms": None, "distance": None, "arrival_ms": None, "queue": []})

    def test_round_robin_only_one_allowed_car(self) -> None:
        """2.8: last = E2 (index 1); only E1 eligible -> first candidate E1; then last = 0."""
        allocator = configured_rr = RoundRobinAllocator()
        configured_rr.configure(example_config())
        r_a = request("A", 1000, 10, 12)
        self.assertEqual(allocator.choose(r_a).elevator_id, "E1")  # last = -1 -> index 0
        allocator.commit(r_a, "E2")  # committed by someone else (ESP): last follows commit
        r_b = request("B", 2000, 3, 5)  # only E1 serves 3 and 5
        self.assertEqual(allocator.choose(r_b).elevator_id, "E1")
        allocator.commit(r_b, "E1")
        r_c = request("C", 3000, 10, 12)
        self.assertEqual(allocator.choose(r_c).elevator_id, "E2")  # index 1 > last 0

    def test_round_robin_cycles_and_reconfigure_resets(self) -> None:
        cfg = config_with([{"id": "A"}, {"id": "B"}, {"id": "C"}])
        allocator = RoundRobinAllocator()
        allocator.configure(cfg)
        chosen = []
        for i in range(5):
            r = request(f"P{i}", 1000 * (i + 1), 0, 5)
            d = allocator.choose(r)
            self.assertEqual(allocator.choose(r).elevator_id, d.elevator_id)  # choose does not advance
            allocator.commit(r, d.elevator_id)
            chosen.append(d.elevator_id)
        self.assertEqual(chosen, ["A", "B", "C", "A", "B"])
        allocator.configure(cfg)
        self.assertEqual(allocator.choose(request("Q", 1000, 0, 5)).elevator_id, "A")

    def test_cost_ties_go_to_config_order(self) -> None:
        """D16 ties: three identical idle cars -> first car; nearest too."""
        cfg = config_with([{"id": "A"}, {"id": "B"}, {"id": "C"}])
        for method in ("cost", "nearest"):
            allocator = make_allocator(method)
            allocator.configure(cfg)
            decision = allocator.choose(request("X", 1000, 4, 9))
            self.assertEqual(len({e.cost_ms for e in decision.evaluations}), 1)
            self.assertEqual(decision.elevator_id, "A", method)

    def test_forced_overflow_d17(self) -> None:
        """D17: every eligible car would exceed capacity -> overflow True and the method applies to all eligible."""
        cfg = config_with([{"id": "A", "max_persons": 1}, {"id": "B", "max_persons": 1}])
        for method in ("cost", "nearest", "round_robin"):
            allocator = make_allocator(method)
            allocator.configure(cfg)
            # Each car gets one rider travelling 0 -> 9 (doors-open report boards it).
            for car_id, rid, t in (("A", "a", 1000), ("B", "b", 1001)):
                r = request(rid, t, 0, 9)
                allocator.commit(r, car_id)
            allocator.on_state(state("A", 3000, 0, (0, 9), persons=1))
            allocator.on_state(state("B", 3001, 0, (0, 9), persons=1))
            # New passenger 0 -> 5 at 3100 (doors open, full): both plans overload at 0.
            decision = allocator.choose(request("X", 3100, 0, 5))
            self.assertTrue(decision.overflow, method)
            self.assertEqual([e.capacity_ok for e in decision.evaluations], [False, False])
            self.assertIn(decision.elevator_id, ("A", "B"))

    def test_capacity_filter_excludes_full_car(self) -> None:
        """D17: the full car is excluded even if it is the cheapest/nearest/next."""
        cfg = config_with([{"id": "A", "max_persons": 1}, {"id": "B", "initial_floor": 20}])
        for method in ("cost", "nearest", "round_robin"):
            allocator = make_allocator(method)
            allocator.configure(cfg)
            allocator.commit(request("a", 1000, 0, 9), "A")
            allocator.on_state(state("A", 3000, 0, (0, 9), persons=1))
            decision = allocator.choose(request("X", 3100, 0, 5))
            self.assertFalse(decision.overflow)
            self.assertEqual(decision.elevator_id, "B", method)

    def test_fleet_errors(self) -> None:
        """5.4: UnknownElevatorError for unknown ID or a car that does not serve the floors; NotConfiguredError."""
        fleet = FleetModel(example_config())
        with self.assertRaises(UnknownElevatorError):
            fleet.car("E9")
        with self.assertRaises(UnknownElevatorError):
            fleet.apply_state(state("E9", 1000, 0, ()))
        with self.assertRaises(UnknownElevatorError):
            fleet.assign(R1, "E2")  # E2 does not serve 7
        for method in ("cost", "nearest", "round_robin"):
            with self.assertRaises(NotConfiguredError):
                make_allocator(method).choose(R1)
        with self.assertRaises(ValueError):
            make_allocator("random")

    def test_seq_is_global_and_only_advanced_by_commit(self) -> None:
        """2.4 seq = global assignment order; choose does not consume a seq."""
        allocator = CostAllocator()
        allocator.configure(example_config())
        r_a, r_b = request("A", 1000, 10, 12), request("B", 1100, 0, 5)
        allocator.choose(r_a)
        allocator.commit(r_a, "E2")
        allocator.choose(r_b)
        allocator.commit(r_b, "E1")
        self.assertEqual(allocator.fleet.car("E2").waiting[0].seq, 0)
        self.assertEqual(allocator.fleet.car("E1").waiting[0].seq, 1)


class _FailingAllocator(CostAllocator):
    def __init__(self, fail_on: str) -> None:
        super().__init__()
        self.fail_on = fail_on

    def choose(self, request: Request):
        if self.fail_on == "choose":
            raise NoEligibleCarError("boom")
        return super().choose(request)

    def commit(self, request: Request, elevator_id: str) -> None:
        if self.fail_on == "commit":
            raise UnknownElevatorError("boom")
        super().commit(request, elevator_id)

    def on_state(self, state) -> None:
        if self.fail_on == "state":
            raise UnknownElevatorError("boom")
        super().on_state(state)


class RecordingAllocatorExtraTest(unittest.TestCase):
    """Covers 5.4 RecordingAllocator ('delegates errors'), 7.4 message log."""

    def make(self, fail_on: str) -> tuple[RecordingAllocator, io.StringIO]:
        buffer = io.StringIO()
        rec = RecordingAllocator(_FailingAllocator(fail_on), MessageLog(buffer), "cost")
        rec.configure(example_config())
        return rec, buffer

    def lines(self, buffer: io.StringIO) -> list[dict]:
        return [json.loads(x) for x in buffer.getvalue().splitlines()]

    def test_inner_choose_raises(self) -> None:
        rec, buffer = self.make("choose")
        with self.assertRaises(NoEligibleCarError):
            rec.choose(R1)
        with self.assertRaises(ElevatorError):
            rec.commit(R1, "E1")  # no matching choose
        self.assertEqual([x["type"] for x in self.lines(buffer)], ["config"])

    def test_inner_commit_raises(self) -> None:
        rec, buffer = self.make("commit")
        rec.choose(R1)
        with self.assertRaises(UnknownElevatorError):
            rec.commit(R1, "E1")
        self.assertEqual([x["type"] for x in self.lines(buffer)], ["config"])

    def test_inner_on_state_raises(self) -> None:
        rec, buffer = self.make("state")
        with self.assertRaises(UnknownElevatorError):
            rec.on_state(R1_DOORS_OPEN_AT_0)
        self.assertEqual([x["type"] for x in self.lines(buffer)], ["config"])

    def test_normal_flow_lines_and_name(self) -> None:
        rec, buffer = self.make("none")
        self.assertEqual(rec.name, "cost")
        rec.commit(R1, rec.choose(R1).elevator_id)
        rec.on_state(R1_DOORS_OPEN_AT_0)
        lines = self.lines(buffer)
        self.assertEqual([x["type"] for x in lines], ["config", "request", "state"])
        self.assertEqual(lines[0]["method"], "cost")
        self.assertEqual(lines[1]["committed"], "E1")
        self.assertEqual(lines[1]["decision"]["cars"][0]["cost_ms"], 19117)
        self.assertEqual(rec.stats(), {"queue_mismatches": 0, "persons_mismatches": 0})


# ======================================================================================
# Property tests on random fleets (fixed seeds) with a std = 0 report driver
# ======================================================================================


def random_config(rng: random.Random) -> BuildingConfig:
    """1-4 cars in the example building (-2..20), random floor sets, speeds, doors, capacities."""
    cars = []
    for i in range(rng.randint(1, 4)):
        if rng.random() < 0.5:
            lo = rng.randint(-2, 10)
            floors: Any = {"min": lo, "max": rng.randint(lo + 1, 20)}
            served = list(range(floors["min"], floors["max"] + 1))
        else:
            served = sorted(rng.sample(range(-2, 21), rng.randint(2, 12)))
            floors = served
        cars.append({
            "id": f"C{i}", "floors": floors, "initial_floor": rng.choice(served),
            "max_persons": rng.randint(1, 8), "max_weight_kg": 2000,
            "door_open_s": rng.choice([1.0, 1.5, 2.0]), "door_close_s": rng.choice([1.2, 2.5]),
            "max_speed_floors_per_s": rng.choice([0.5, 0.8, 1.2, 2.5]),
            "acceleration_floors_per_s2": rng.choice([0.3, 0.4, 1.0]),
            "boarding_time_s": {"mean": rng.choice([0.8, 1.2]), "std": 0.0, "min": 0.3},
        })
    return config_with(cars)


def random_requests(rng: random.Random, config: BuildingConfig, n: int) -> list[Request]:
    trips = [(s, d) for s in range(-2, 21) for d in range(-2, 21) if s != d and config.servable(s, d)]
    t = 0
    out = []
    for i in range(n):
        t += rng.choice([0, 0, 500, 1500, 4000, 9000])
        s, d = rng.choice(trips)
        out.append(Request(f"P{i}", t, s, d))
    return out


class ReportDriver:
    """Tiny std = 0 stand-in for the simulator, built only from annex B: it emits the state reports a
    car would send if every duration equals the model's mean (doors open, departure, idle). It is NOT the
    simulator (T10-T12); it only lets the property tests reach every model phase."""

    def __init__(self, allocator: FleetAllocator) -> None:
        self.allocator = allocator

    def next_event(self, car: CarModel):
        spec = car.spec
        if car.phase is ModelPhase.OPENING:
            return car.t_open_ms, state(car.elevator_id, car.t_open_ms, car.floor, tuple(car.plan.queue()))
        if car.phase is ModelPhase.AT_FLOOR:
            t = car.exchange_end_ms + spec.door_close_ms
            q = tuple(car.plan.queue())
            if q and q[0] == car.floor:
                # Full car (D21: no reopen): it leaves; those left at this floor are refused (forgotten,
                # D8 retry not simulated here). The reported queue no longer contains this floor.
                q = q[1:]
            return t, state(car.elevator_id, t, car.floor, q, persons=len(car.riders) if q else None)
        if car.phase is ModelPhase.MOVING:
            t = car.t0_ms + car.table.travel_ms(abs(car.target - car.floor)) + spec.door_open_ms
            return t, state(car.elevator_id, t, car.target, tuple(car.plan.queue()))
        return None

    def run_until(self, time_ms: int | None) -> list:
        """Apply every report due at or before ``time_ms`` (None = until all cars are idle)."""
        applied = []
        while True:
            events = [e for e in (self.next_event(c) for c in self.allocator.fleet.cars) if e is not None]
            events = [e for e in events if time_ms is None or e[0] <= time_ms]
            if not events:
                return applied
            t, st = min(events, key=lambda e: e[0])
            self.allocator.on_state(st)
            applied.append(st)


class PropertyTest(unittest.TestCase):
    """Covers 2.4-2.8 invariants, D7, D16 (integers only), D17, D22, 5.4 'choose never changes the model',
    determinism (D1 equivalence relies on it). Seeds are fixed."""

    SEEDS = range(40)
    N_REQUESTS = 25

    def run_scenario(self, method: str, seed: int, with_reports: bool, checks: bool = True) -> list[dict]:
        rng = random.Random(seed)
        config = random_config(rng)
        requests = random_requests(rng, config, self.N_REQUESTS)
        allocator = make_allocator(method)
        allocator.configure(config)
        driver = ReportDriver(allocator)
        trace: list[dict] = []
        for r in requests:
            if with_reports:
                driver.run_until(r.time_ms)
            before = allocator.fleet.snapshot()
            decision = allocator.choose(r)
            if checks:
                self.assertEqual(allocator.fleet.snapshot(), before, "choose changed the model")
                self.assertEqual(allocator.choose(r).to_wire(), decision.to_wire(), "choose not idempotent")
                self.check_decision(allocator, config, r, decision)
            allocator.commit(r, decision.elevator_id)
            if checks:
                self.check_cars(allocator)
            trace.append({"decision": decision.to_wire(), "snapshot": allocator.fleet.snapshot()})
        if with_reports:
            driver.run_until(None)
            trace.append({"final": allocator.fleet.snapshot(), "stats": allocator.stats()})
        return trace

    def check_decision(self, allocator: FleetAllocator, config: BuildingConfig, r: Request, decision) -> None:
        evals = decision.evaluations
        self.assertEqual([e.elevator_id for e in evals], [s.id for s in config.elevators])
        chosen_spec = config.elevator(decision.elevator_id)
        self.assertTrue(chosen_spec.serves(r.src, r.dst), "chosen car does not serve src and dst")
        for e, spec in zip(evals, config.elevators):
            self.assertEqual(e.eligible, spec.serves(r.src, r.dst))
            wire = e.to_wire()
            if not e.eligible:
                continue
            for key in ("cost_ms", "distance", "arrival_ms"):
                self.assertTrue(is_int(wire[key]), f"{key} is {type(wire[key]).__name__}")
            self.assertTrue(all(is_int(f) for f in wire["queue"]))
            self.assertGreaterEqual(e.cost_ms, 0)
            self.assertGreaterEqual(e.arrival_ms - r.time_ms, spec.door_open_ms)
            self.assertGreaterEqual(e.distance, 0)
            car = allocator.fleet.car(e.elevator_id)
            boards_now = (car.phase is ModelPhase.AT_FLOOR and car.floor == r.src
                          and r.time_ms < car.exchange_end_ms and len(car.riders) < spec.capacity)
            if not boards_now:  # rule 1 of 2.5: a passenger boarding now has no src stop
                self.assertIn(r.src, e.queue)
            self.assertIn(r.dst, e.queue)
            self.assertTrue(all(spec.serves_floor(f) for f in e.queue), "queue floor outside the car's floors")
        eligible = [e for e in evals if e.eligible]
        with_room = [e for e in eligible if e.capacity_ok]
        candidates = with_room or eligible
        self.assertEqual(decision.overflow, not with_room)
        self.assertIn(decision.elevator_id, [c.elevator_id for c in candidates])
        if allocator.name in ("cost", "nearest"):
            key = "cost_ms" if allocator.name == "cost" else "distance"
            best = min(getattr(c, key) for c in candidates)
            first_best = next(c for c in candidates if getattr(c, key) == best)
            self.assertEqual(decision.elevator_id, first_best.elevator_id)

    def check_cars(self, allocator: FleetAllocator) -> None:
        for car in allocator.fleet.cars:
            plan = car.plan
            queue = plan.queue()
            self.assertTrue(all(car.spec.serves_floor(f) for f in queue))
            board_at = {pid: i for i, s in enumerate(plan.stops) for pid in s.boards}
            exit_at = {pid: i for i, s in enumerate(plan.stops) for pid in s.exits}
            for w in car.waiting:
                self.assertIn(w.src, queue)
                self.assertIn(w.dst, queue)
                self.assertLess(board_at[w.pid], exit_at[w.pid])
            for r in car.riders:
                self.assertIn(r.pid, exit_at)
            for value in car.snapshot().values():
                self.assertNotIsInstance(value, float)

    def test_properties_without_reports(self) -> None:
        for method in ("cost", "nearest", "round_robin"):
            for seed in self.SEEDS:
                with self.subTest(method=method, seed=seed):
                    self.run_scenario(method, seed, with_reports=False)

    def test_properties_with_std0_reports(self) -> None:
        """With reports, every phase is reached; at the end everyone is delivered and all cars are idle."""
        for method in ("cost", "nearest", "round_robin"):
            for seed in self.SEEDS:
                with self.subTest(method=method, seed=seed):
                    trace = self.run_scenario(method, seed, with_reports=True)
                    for car in trace[-1]["final"]:
                        self.assertEqual(car["phase"], "IDLE")
                        self.assertEqual((car["riders"], car["waiting"], car["queue"]), ([], [], []))

    def test_determinism_two_runs(self) -> None:
        for method in ("cost", "nearest", "round_robin"):
            for seed in (1, 2, 3):
                self.assertEqual(self.run_scenario(method, seed, True, checks=False),
                                 self.run_scenario(method, seed, True, checks=False))


class QueueConsistencyStd0Test(unittest.TestCase):
    """D15 note: with every std = 0, queue received == queue planned (mismatch counters stay at zero).
    Uses the same std = 0 report driver, with capacities large enough that nobody is refused."""

    def test_no_queue_mismatch_with_large_capacity(self) -> None:
        failures = []
        for method in ("cost", "nearest", "round_robin"):
            for seed in range(40):
                rng = random.Random(1000 + seed)
                config = random_config(rng)
                raw = example_raw()
                raw["building"]["elevators"] = [
                    {**e, "max_persons": 50, "max_weight_kg": 5000} for e in config.raw["building"]["elevators"]]
                config = BuildingConfig.from_wire(raw)
                requests = random_requests(rng, config, 25)
                allocator = make_allocator(method)
                allocator.configure(config)
                driver = ReportDriver(allocator)
                for r in requests:
                    driver.run_until(r.time_ms)
                    allocator.commit(r, allocator.choose(r).elevator_id)
                driver.run_until(None)
                if allocator.stats() != {"queue_mismatches": 0, "persons_mismatches": 0}:
                    failures.append((method, seed, allocator.stats()))
        self.assertEqual(failures, [])


if __name__ == "__main__":
    unittest.main()
