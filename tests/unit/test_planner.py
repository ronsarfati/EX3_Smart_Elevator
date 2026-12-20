"""T7 acceptance tests: anchor resolution (design 2.3) and stop planner (design 2.4, annex A)."""

import random
import unittest

from elevator.core.motion import MotionTable
from elevator.core.planner import Anchor, AnchorResolver, MotionState, Plan, PlanPassenger, StopPlanner
from elevator.domain.config import FloorSet

E1_TABLE = MotionTable(800, 300, 22)  # travel_ms[7] = 11417, brake_ms[7] = 8750, brake_ms[1] = 1826
E1_FLOORS = FloorSet(tuple(range(-2, 21)))
E2_TABLE = MotionTable(1200, 400, 20)  # brake_ms[10] = 8333, brake_ms[11] = 9167
E2_FLOORS = FloorSet((0,) + tuple(range(10, 21)))


def passenger(pid: str, src: int, dst: int, seq: int) -> PlanPassenger:
    return PlanPassenger(pid=pid, src=src, dst=dst, seq=seq)


def rider(pid: str, dst: int, seq: int) -> PlanPassenger:
    """A rider's ``src`` is irrelevant to the planner; any floor different from ``dst`` will do."""
    return PlanPassenger(pid=pid, src=dst + 100, dst=dst, seq=seq)


class AnnexATableTest(unittest.TestCase):
    """The four cases of annex A's table."""

    def test_going_up_rider_to_7_waiting_behind_and_down(self) -> None:
        plan = StopPlanner.plan(
            Anchor(floor=5, direction=1, stopped=False),
            [rider("r", 7, 0)],
            [passenger("a", 3, 8, 1), passenger("b", 9, 2, 2)],
        )
        self.assertEqual(plan.queue(), [7, 9, 2, 3, 8])

    def test_going_up_down_passenger_boards_at_first_stop_at_9(self) -> None:
        plan = StopPlanner.plan(
            Anchor(floor=5, direction=1, stopped=False),
            [rider("r", 9, 0)],
            [passenger("a", 9, 2, 1), passenger("b", 9, 12, 2), passenger("c", 4, 10, 3)],
        )
        self.assertEqual(plan.queue(), [9, 12, 2, 4, 10])
        self.assertEqual(plan.stops[0].exits, ("r",))
        self.assertEqual(plan.stops[0].boards, ("a", "b"))

    def test_idle_at_5_request_3_to_8(self) -> None:
        newcomer = passenger("n", 3, 8, 0)
        anchor = AnchorResolver.resolve(MotionState.stopped(5), 0, E1_TABLE, E1_FLOORS, [], newcomer)
        self.assertEqual(anchor, Anchor(floor=5, direction=-1, stopped=True))
        self.assertEqual(StopPlanner.plan(anchor, [], [newcomer]).queue(), [3, 8])

    def test_doors_open_at_5_rider_to_7_new_request_5_to_6_boards_now(self) -> None:
        # The newcomer already boarded (CarModel rule 1), so it is a rider; reference queue was [7].
        newcomer = passenger("n", 5, 6, 1)
        anchor = AnchorResolver.resolve(MotionState.stopped(5), 0, E1_TABLE, E1_FLOORS, [7], newcomer)
        plan = StopPlanner.plan(anchor, [rider("r", 7, 0), newcomer], [])
        self.assertEqual(plan.queue(), [6, 7])


class AnchorMovingTest(unittest.TestCase):
    def test_first_reachable_floor_before_braking(self) -> None:
        # E1 left 0 at t0 = 8800 toward 7; at 9850 (1050 ms) floor 1 is still reachable (brake_ms[1] = 1826).
        anchor = AnchorResolver.resolve(MotionState.moving_from(0, 8800, 7), 9850, E1_TABLE, E1_FLOORS, [7], None)
        self.assertEqual(anchor, Anchor(floor=1, direction=1, stopped=False))

    def test_later_floor_once_braking_point_passed(self) -> None:
        # 3000 ms after departure: brake_ms[2] = 2582 < 3000 <= brake_ms[3] = 3750 -> p = 3.
        anchor = AnchorResolver.resolve(MotionState.moving_from(0, 0, 7), 3000, E1_TABLE, E1_FLOORS, [7], None)
        self.assertEqual(anchor, Anchor(floor=3, direction=1, stopped=False))

    def test_moving_down(self) -> None:
        anchor = AnchorResolver.resolve(MotionState.moving_from(10, 0, 2), 0, E1_TABLE, E1_FLOORS, [2], None)
        self.assertEqual(anchor, Anchor(floor=9, direction=-1, stopped=False))

    def test_exactly_at_target_brake_point_is_not_forced(self) -> None:
        anchor = AnchorResolver.resolve(MotionState.moving_from(0, 0, 7), 8750, E1_TABLE, E1_FLOORS, [7], None)
        self.assertEqual(anchor, Anchor(floor=7, direction=1, stopped=False))

    def test_forced_stop_when_braking_begun(self) -> None:
        # [C2] 9000 ms > brake_ms[7] = 8750 and < travel_ms[7] = 11417: target 7 is a forced stop.
        anchor = AnchorResolver.resolve(MotionState.moving_from(0, 0, 7), 9000, E1_TABLE, E1_FLOORS, [7, 10], None)
        self.assertEqual(anchor, Anchor(floor=7, direction=1, stopped=True))

    def test_forced_stop_with_minus_d_passenger_at_target_serves_target_first(self) -> None:
        anchor = AnchorResolver.resolve(MotionState.moving_from(0, 0, 7), 9000, E1_TABLE, E1_FLOORS, [10], None)
        plan = StopPlanner.plan(anchor, [rider("r", 10, 0)], [passenger("down", 7, 3, 1)])
        # Without [C1] the queue would be [10, 7, 3] although the car must stop at 7.
        self.assertEqual(plan.queue(), [7, 10, 3])
        self.assertEqual(plan.stops[0].boards, ("down",))

    def test_arrived_car_is_resolved_as_stopped_at_target(self) -> None:
        # [C2] 12000 ms >= travel_ms[7] = 11417; direction from the reference queue (next floor 2 is below).
        anchor = AnchorResolver.resolve(MotionState.moving_from(0, 0, 7), 12000, E1_TABLE, E1_FLOORS, [7, 2], None)
        self.assertEqual(anchor, Anchor(floor=7, direction=-1, stopped=True))

    def test_skip_floor_car_going_up_skips_unserved_floors(self) -> None:
        # E2 serves 0 and 10..20: leaving 0 toward 12, the first floor it can stop at is 10.
        anchor = AnchorResolver.resolve(MotionState.moving_from(0, 0, 12), 100, E2_TABLE, E2_FLOORS, [12], None)
        self.assertEqual(anchor, Anchor(floor=10, direction=1, stopped=False))
        # 9000 ms: brake_ms[10] = 8333 passed, brake_ms[11] = 9167 not yet -> 11.
        anchor = AnchorResolver.resolve(MotionState.moving_from(0, 0, 12), 9000, E2_TABLE, E2_FLOORS, [12], None)
        self.assertEqual(anchor, Anchor(floor=11, direction=1, stopped=False))

    def test_skip_floor_car_going_down(self) -> None:
        anchor = AnchorResolver.resolve(MotionState.moving_from(12, 0, 0), 0, E2_TABLE, E2_FLOORS, [0], None)
        self.assertEqual(anchor, Anchor(floor=11, direction=-1, stopped=False))
        anchor = AnchorResolver.resolve(MotionState.moving_from(10, 0, 0), 0, E2_TABLE, E2_FLOORS, [0], None)
        self.assertEqual(anchor, Anchor(floor=0, direction=-1, stopped=False))


class AnchorStoppedDirectionTest(unittest.TestCase):
    """[C4] direction of a stopped car."""

    def resolve(self, reference: list[int], newcomer: PlanPassenger | None) -> int:
        return AnchorResolver.resolve(MotionState.stopped(5), 0, E1_TABLE, E1_FLOORS, reference, newcomer).direction

    def test_first_reference_floor_different_from_current(self) -> None:
        self.assertEqual(self.resolve([5, 5, 8], passenger("n", 2, 0, 0)), 1)
        self.assertEqual(self.resolve([5, 2, 9], None), -1)

    def test_newcomer_src_then_dst(self) -> None:
        self.assertEqual(self.resolve([], passenger("n", 7, 0, 0)), 1)
        self.assertEqual(self.resolve([5], passenger("n", 2, 9, 0)), -1)
        self.assertEqual(self.resolve([], passenger("n", 5, 3, 0)), -1)
        self.assertEqual(self.resolve([], passenger("n", 5, 6, 0)), 1)

    def test_nothing_known_goes_up(self) -> None:
        self.assertEqual(self.resolve([], None), 1)


class StopPlannerRulesTest(unittest.TestCase):
    def test_stopped_car_takes_minus_d_passenger_at_its_floor_first(self) -> None:
        # [C1] Stopped at 5 going up (rider to 9): the 5 -> 2 passenger boards at 5 first.
        plan = StopPlanner.plan(Anchor(5, 1, True), [rider("r", 9, 0)], [passenger("down", 5, 2, 1)])
        self.assertEqual(plan.queue(), [5, 9, 2])

    def test_moving_car_does_not_apply_c1(self) -> None:
        plan = StopPlanner.plan(Anchor(5, 1, False), [rider("r", 9, 0)], [passenger("down", 5, 2, 1)])
        self.assertEqual(plan.queue(), [9, 5, 2])

    def test_empty_plan(self) -> None:
        plan = StopPlanner.plan(Anchor(0, 1, True), [], [])
        self.assertEqual(plan, Plan.EMPTY)
        self.assertTrue(plan.is_empty())
        self.assertEqual(plan.queue(), [])

    def test_exits_and_boards_in_seq_order_whatever_the_input_order(self) -> None:
        plan = StopPlanner.plan(
            Anchor(0, 1, True),
            [rider("r2", 4, 5), rider("r1", 4, 2)],
            [passenger("w2", 4, 8, 6), passenger("w1", 4, 9, 3)],
        )
        self.assertEqual(plan.queue(), [4, 8, 9])
        self.assertEqual(plan.stops[0].exits, ("r1", "r2"))
        self.assertEqual(plan.stops[0].boards, ("w1", "w2"))

    def test_rider_at_anchor_floor_exits_there(self) -> None:
        plan = StopPlanner.plan(Anchor(3, 1, False), [rider("r", 3, 0)], [])
        self.assertEqual(plan.queue(), [3])


class StopPlannerPropertyTest(unittest.TestCase):
    """500 seeded random inputs: the plan is always complete and consistent."""

    def test_random_inputs(self) -> None:
        rng = random.Random("planner-property")
        for case in range(500):
            anchor = Anchor(floor=rng.randint(-2, 20), direction=rng.choice((1, -1)), stopped=rng.random() < 0.5)
            seq = 0
            riders: list[PlanPassenger] = []
            waiting: list[PlanPassenger] = []
            for _ in range(rng.randint(0, 6)):
                riders.append(rider(f"r{seq}", rng.randint(-2, 20), seq))
                seq += 1
            for _ in range(rng.randint(0, 8)):
                src, dst = rng.sample(range(-2, 21), 2)
                waiting.append(passenger(f"w{seq}", src, dst, seq))
                seq += 1
            with self.subTest(case=case, anchor=anchor, riders=riders, waiting=waiting):
                self.check_plan(StopPlanner.plan(anchor, riders, waiting), riders, waiting)

    def check_plan(self, plan: Plan, riders: list[PlanPassenger], waiting: list[PlanPassenger]) -> None:
        exit_index: dict[str, int] = {}
        board_index: dict[str, int] = {}
        for index, stop in enumerate(plan.stops):
            self.assertTrue(stop.exits or stop.boards, "a stop where nobody exits or boards")
            for pid in stop.exits:
                self.assertNotIn(pid, exit_index)
                exit_index[pid] = index
            for pid in stop.boards:
                self.assertNotIn(pid, board_index)
                board_index[pid] = index
        # Every passenger served exactly once, at the right floors, src before dst.
        self.assertEqual(set(exit_index), {p.pid for p in riders + waiting})
        self.assertEqual(set(board_index), {p.pid for p in waiting})
        for p in riders:
            self.assertEqual(plan.stops[exit_index[p.pid]].floor, p.dst)
        for p in waiting:
            self.assertEqual(plan.stops[board_index[p.pid]].floor, p.src)
            self.assertLess(board_index[p.pid], exit_index[p.pid])
        queue = plan.queue()
        for a, b in zip(queue, queue[1:]):
            self.assertNotEqual(a, b, f"two equal consecutive floors in {queue}")


if __name__ == "__main__":
    unittest.main()
