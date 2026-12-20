"""T8 acceptance tests: timeline estimator (design 2.6) and car model (design 2.5, 2.7, annexes B and C)."""

import unittest

from elevator.core.car_model import CarModel, ModelPhase
from elevator.core.timeline import TimelineEstimator
from tests.unit.core_fixtures import (
    R1,
    R1_DEPARTURE,
    R1_DOORS_OPEN_AT_0,
    R1_DOORS_OPEN_AT_7,
    R1_IDLE_AT_7,
    R2,
    config_with,
    example_config,
    make_car,
    request,
    state,
)


def example_cars() -> tuple[CarModel, CarModel]:
    e1, e2 = example_config().elevators
    return make_car(e1), make_car(e2)


def tiny_e1() -> CarModel:
    """E1 of the example with room for one passenger only."""
    return make_car(config_with([{"id": "E1", "max_persons": 1}]).elevators[0])


def e1_with_r1_on_board() -> CarModel:
    """E1 after R1 was committed and the doors opened at 0 (AT_FLOOR, exchange ends at 6300)."""
    e1, _ = example_cars()
    e1.assign(R1, 0)
    e1.apply_state(R1_DOORS_OPEN_AT_0)
    return e1


class GoldenValuesTest(unittest.TestCase):
    """Design 2.15 (D30)."""

    def test_r1_on_e1(self) -> None:
        # 3.100 + 2.0 open = 5.100 pickup; + 1.2 board + 2.5 close + 11.417 travel + 2.0 open = 22.217.
        e1, e2 = example_cars()
        evaluation = e1.evaluate(R1, 0)
        self.assertTrue(evaluation.eligible)
        self.assertTrue(evaluation.capacity_ok)
        self.assertEqual(evaluation.cost_ms, 19117)
        self.assertEqual(evaluation.arrival_ms, 22217)
        self.assertEqual(evaluation.queue, (0, 7))
        self.assertEqual(evaluation.distance, 0)
        self.assertFalse(e2.evaluate(R1, 0).eligible)  # E2 does not serve floor 7

    def test_r1_commit_opens_doors_and_pickup_is_5100(self) -> None:
        e1, _ = example_cars()
        e1.assign(R1, 0)
        self.assertIs(e1.phase, ModelPhase.OPENING)
        self.assertEqual(e1.t_open_ms, 5100)
        timeline = TimelineEstimator.estimate(e1, e1.plan, 3100)
        self.assertEqual(timeline.pickup_ms, {"R1": 5100})
        self.assertEqual(timeline.dropoff_ms, {"R1": 22217})
        self.assertEqual(timeline.stop_open_ms, (5100, 22217))

    def test_r2_costs_on_both_cars(self) -> None:
        e1, e2 = example_cars()
        e1.assign(R1, 0)
        e1.apply_state(R1_DOORS_OPEN_AT_0)
        e1.apply_state(R1_DEPARTURE)
        # E1: moving 0 -> 7 since 8.800; R2 waits behind -> [7, 0, 12].
        # R2 doors open at 0: 22.217 + 1.2 + 2.5 + 11.417 + 2.0 = 39.334; at 12: + 1.2 + 2.5 + 17.667 + 2.0 = 62.701.
        # Cost = 62.701 - 9.850 = 52.851, R1 not delayed (7 still first).
        on_e1 = e1.evaluate(R2, 1)
        self.assertEqual(on_e1.cost_ms, 52851)
        self.assertEqual(on_e1.arrival_ms, 62701)
        self.assertEqual(on_e1.queue, (7, 0, 12))
        self.assertEqual(on_e1.distance, 1)  # at 9.850 E1 can still stop at floor 1
        # E2: idle at 10 -> [0, 12]. Doors open at 0: 9.850 + 11.333 + 1.8 = 22.983;
        # at 12: + 1.0 + 2.2 + 13.000 + 1.8 = 40.983. Cost = 31.133.
        on_e2 = e2.evaluate(R2, 1)
        self.assertEqual(on_e2.cost_ms, 31133)
        self.assertEqual(on_e2.arrival_ms, 40983)
        self.assertEqual(on_e2.queue, (0, 12))
        self.assertEqual(on_e2.distance, 10)

    def test_r2_on_e2_pickup_22983(self) -> None:
        _, e2 = example_cars()
        e2.assign(R2, 1)
        self.assertIs(e2.phase, ModelPhase.MOVING)
        timeline = TimelineEstimator.estimate(e2, e2.plan, 9850)
        self.assertEqual(timeline.pickup_ms, {"R2": 22983})
        self.assertEqual(timeline.dropoff_ms, {"R2": 40983})

    def test_snapshot_matches_design_7_1_example(self) -> None:
        e1, _ = example_cars()
        e1.assign(R1, 0)
        e1.apply_state(R1_DOORS_OPEN_AT_0)
        e1.apply_state(R1_DEPARTURE)
        self.assertEqual(
            e1.snapshot(),
            {"elevator_id": "E1", "phase": "MOVING", "floor": 0, "t0_ms": 8800, "target": 7, "t_open_ms": None,
             "exchange_end_ms": None, "queue": [7], "riders": ["R1"], "waiting": [], "queue_mismatches": 0,
             "persons_mismatches": 0},
        )


class StateTransitionsTest(unittest.TestCase):
    """Annex B: doors fully open, departure, closed with nothing to do."""

    def test_full_r1_cycle_without_mismatch(self) -> None:
        e1, _ = example_cars()
        e1.assign(R1, 0)
        e1.apply_state(R1_DOORS_OPEN_AT_0)
        self.assertIs(e1.phase, ModelPhase.AT_FLOOR)
        self.assertEqual((e1.t_open_ms, e1.exchange_end_ms), (5100, 6300))
        self.assertEqual([p.pid for p in e1.riders], ["R1"])
        self.assertEqual(e1.plan.queue(), [7])

        e1.apply_state(R1_DEPARTURE)
        self.assertIs(e1.phase, ModelPhase.MOVING)
        self.assertEqual((e1.floor, e1.t0_ms, e1.target), (0, 8800, 7))

        e1.apply_state(R1_DOORS_OPEN_AT_7)
        self.assertIs(e1.phase, ModelPhase.AT_FLOOR)
        self.assertEqual(e1.floor, 7)
        self.assertEqual(e1.riders, ())
        self.assertEqual(e1.exchange_end_ms, 22217 + 1200)  # one exit

        e1.apply_state(R1_IDLE_AT_7)
        self.assertIs(e1.phase, ModelPhase.IDLE)
        self.assertEqual((e1.floor, e1.t0_ms), (7, 25917))
        self.assertTrue(e1.plan.is_empty())
        self.assertEqual((e1.queue_mismatches, e1.persons_mismatches), (0, 0))

    def test_doors_open_refused_passenger_is_forgotten(self) -> None:
        car = tiny_e1()
        car.assign(request("A", 1000, 0, 5), 0)
        car.assign(request("B", 1500, 0, 6), 1)
        self.assertEqual(car.plan.queue(), [0, 5, 6])
        # The simulator lets A in, refuses B (full) and reports its replanned queue.
        car.apply_state(state("E1", 3000, 0, (0, 5), persons=1))
        self.assertEqual([p.pid for p in car.riders], ["A"])
        self.assertEqual(car.waiting, ())
        self.assertEqual(car.exchange_end_ms, 3000 + 1200)
        self.assertEqual(car.queue_mismatches, 0)

    def test_departure_boards_late_passenger_c5(self) -> None:
        car = e1_with_r1_on_board()
        car.assign(request("B", 7000, 0, 9), 1)  # after the exchange end (6300): waits, doors reopen
        self.assertIs(car.phase, ModelPhase.OPENING)
        self.assertEqual(car.t_open_ms, 9000)
        # The real car let B in without a new doors-open report (e.g. a longer real boarding time).
        car.apply_state(state("E1", 10000, 0, (7, 9), persons=2))
        self.assertEqual([p.pid for p in car.riders], ["R1", "B"])
        self.assertEqual(car.waiting, ())
        self.assertIs(car.phase, ModelPhase.MOVING)
        self.assertEqual((car.floor, car.t0_ms, car.target), (0, 10000, 7))
        self.assertEqual((car.queue_mismatches, car.persons_mismatches), (0, 0))

    def test_departure_forgets_late_passenger_when_full_c5(self) -> None:
        car = tiny_e1()
        car.assign(request("A", 1000, 0, 5), 0)
        car.apply_state(state("E1", 3000, 0, (0, 5), persons=1))
        car.assign(request("B", 5000, 0, 6), 1)  # full: no board-now, no reopen
        self.assertIs(car.phase, ModelPhase.AT_FLOOR)
        car.apply_state(state("E1", 6700, 0, (5,), persons=1))
        self.assertEqual([p.pid for p in car.riders], ["A"])
        self.assertEqual(car.waiting, ())
        self.assertEqual(car.queue_mismatches, 0)

    def test_departure_persons_mismatch_counted_not_corrected(self) -> None:
        car = e1_with_r1_on_board()
        car.apply_state(state("E1", 8800, 0, (7,), persons=3))
        self.assertEqual(car.persons_mismatches, 1)
        self.assertEqual(len(car.riders), 1)

    def test_departure_without_persons_is_not_checked(self) -> None:
        car = e1_with_r1_on_board()
        car.apply_state(state("E1", 8800, 0, (7,)))
        self.assertEqual(car.persons_mismatches, 0)

    def test_queue_mismatch_counted(self) -> None:
        car = e1_with_r1_on_board()
        car.apply_state(state("E1", 8800, 0, (9,), persons=1))  # the model plans [7]
        self.assertEqual(car.queue_mismatches, 1)
        self.assertEqual(car.target, 9)  # the report is believed for the motion

    def test_idle_with_planned_work_counts_a_mismatch(self) -> None:
        e1, _ = example_cars()
        e1.assign(request("A", 1000, 3, 5), 0)
        e1.apply_state(state("E1", 2000, 0, ()))
        self.assertIs(e1.phase, ModelPhase.IDLE)
        self.assertEqual(e1.queue_mismatches, 1)

    def test_exact_duplicate_state_ignored(self) -> None:
        car = e1_with_r1_on_board()
        before = car.snapshot()
        car.apply_state(R1_DOORS_OPEN_AT_0)  # applied again it would reset the exchange end to 5100
        self.assertEqual(car.snapshot(), before)
        self.assertEqual(car.exchange_end_ms, 6300)


class AssignRulesTest(unittest.TestCase):
    """Design 2.5 ``assign`` and [C3]."""

    def test_board_now_while_doors_open(self) -> None:
        car = e1_with_r1_on_board()
        car.assign(request("N", 6000, 0, 3), 1)  # 6000 < exchange end 6300
        self.assertIs(car.phase, ModelPhase.AT_FLOOR)
        self.assertEqual([p.pid for p in car.riders], ["R1", "N"])
        self.assertEqual(car.exchange_end_ms, 6300 + 1200)
        self.assertEqual(car.plan.queue(), [3, 7])
        # No pickup entry for someone who boarded now (the caller records pickup = now).
        timeline = TimelineEstimator.estimate(car, car.plan, 6000)
        self.assertEqual(timeline.pickup_ms, {})
        self.assertEqual(sorted(timeline.dropoff_ms), ["N", "R1"])

    def test_annex_a_case_4_doors_open_rider_to_7_request_5_to_6(self) -> None:
        e1, _ = example_cars()
        e1.assign(request("R", 1000, 5, 7), 0)
        e1.apply_state(state("E1", 20000, 5, (5, 7), persons=1))
        e1.assign(request("N", 20500, 5, 6), 1)
        self.assertEqual(e1.plan.queue(), [6, 7])
        self.assertEqual(e1.waiting, ())

    def test_reopen_after_exchange_end(self) -> None:
        car = e1_with_r1_on_board()
        car.assign(request("N", 6300, 0, 3), 1)  # exactly at the exchange end: doors assumed closing
        self.assertIs(car.phase, ModelPhase.OPENING)
        self.assertEqual(car.t_open_ms, 6300 + 2000)
        self.assertEqual(car.plan.queue(), [0, 3, 7])
        timeline = TimelineEstimator.estimate(car, car.plan, 6300)
        self.assertEqual(timeline.pickup_ms, {"N": 8300})

    def test_idle_car_assigned_elsewhere_departs_at_once(self) -> None:
        e1, _ = example_cars()
        e1.assign(request("A", 1000, 3, 5), 0)
        self.assertIs(e1.phase, ModelPhase.MOVING)
        self.assertEqual((e1.floor, e1.t0_ms, e1.target), (0, 1000, 3))

    def test_moving_car_retargets_to_nearer_stop(self) -> None:
        e1, _ = example_cars()
        e1.assign(request("A", 0, 0, 7), 0)
        e1.apply_state(state("E1", 2000, 0, (0, 7), persons=1))
        e1.apply_state(state("E1", 5700, 0, (7,), persons=1))
        e1.assign(request("B", 6000, 3, 9), 1)  # 300 ms after departure: floor 3 still reachable
        self.assertEqual(e1.target, 3)
        self.assertEqual(e1.plan.queue(), [3, 7, 9])

    def test_moving_car_keeps_target_once_braking(self) -> None:
        e1, _ = example_cars()
        e1.assign(request("A", 0, 0, 7), 0)
        e1.apply_state(state("E1", 2000, 0, (0, 7), persons=1))
        e1.apply_state(state("E1", 5700, 0, (7,), persons=1))
        e1.assign(request("B", 5700 + 9000, 7, 2), 1)  # braking toward 7 has begun
        self.assertEqual(e1.target, 7)
        self.assertEqual(e1.plan.queue(), [7, 2])


class TimelineRulesTest(unittest.TestCase):
    def test_at_floor_uses_now_when_departure_is_overdue(self) -> None:
        car = e1_with_r1_on_board()
        # Expected departure 6300 + 2500 = 8800; arrival 8800 + 11417 + 2000.
        self.assertEqual(TimelineEstimator.estimate(car, car.plan, 7000).dropoff_ms, {"R1": 22217})
        # No departure report by 20000: never assume a departure in the past (annex B).
        self.assertEqual(TimelineEstimator.estimate(car, car.plan, 20000).dropoff_ms, {"R1": 20000 + 11417 + 2000})

    def test_capacity_exceeded_in_plan(self) -> None:
        car = tiny_e1()
        car.assign(request("A", 1000, 0, 5), 0)
        evaluation = car.evaluate(request("B", 1500, 0, 6), 1)
        self.assertFalse(evaluation.capacity_ok)
        later = car.evaluate(request("C", 1500, 5, 6), 1)  # boards when A has left
        self.assertTrue(later.capacity_ok)

    def test_cost_includes_delay_to_assigned_passengers(self) -> None:
        e1, _ = example_cars()
        e1.assign(request("A", 0, 0, 10), 0)
        before = TimelineEstimator.estimate(e1, e1.plan, 100).dropoff_ms["A"]
        evaluation = e1.evaluate(request("B", 100, 0, 5), 1)  # extra stop at 5 delays A
        after_own = evaluation.arrival_ms - 100
        self.assertGreater(evaluation.cost_ms, after_own)
        # A's delay = B's exchange at 0 plus the extra stop at 5 (travel split, doors, exit).
        delay = evaluation.cost_ms - after_own
        t = e1.table
        expected = 1200 + (t.travel_ms(5) + 2000 + 1200 + 2500 + t.travel_ms(5)) - t.travel_ms(10)
        self.assertEqual(delay, expected)
        # Without B: doors open at 2000, A boards (1200), closing (2500), 10 floors, doors open (2000).
        self.assertEqual(before, 2000 + 1200 + 2500 + t.travel_ms(10) + 2000)


class EvaluatePurityTest(unittest.TestCase):
    def test_evaluate_leaves_model_unchanged(self) -> None:
        for car in (e1_with_r1_on_board(), example_cars()[1]):
            before = car.snapshot()
            car.evaluate(request("X", 6000, 0, 12), 5)
            car.evaluate(request("Y", 6000, 0, 3), 6)
            self.assertEqual(car.snapshot(), before)

    def test_copy_is_independent(self) -> None:
        car = e1_with_r1_on_board()
        clone = car.copy()
        clone.assign(request("X", 6000, 0, 3), 1)
        self.assertEqual([p.pid for p in car.riders], ["R1"])
        self.assertEqual([p.pid for p in clone.riders], ["R1", "X"])

    def test_not_eligible_car(self) -> None:
        _, e2 = example_cars()
        evaluation = e2.evaluate(request("X", 0, 0, 5), 0)
        self.assertEqual(evaluation.to_wire(), {"elevator_id": "E2", "eligible": False, "capacity_ok": False,
                                                "cost_ms": None, "distance": None, "arrival_ms": None, "queue": []})


if __name__ == "__main__":
    unittest.main()
