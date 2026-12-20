"""T12 tests of ``SimulationEngine``: call order (2.10), equal-time rules (D23), live requests,
door button, snapshot, and rejection of an invalid decision (R71)."""

from __future__ import annotations

import unittest

from elevator.core.allocators import Allocator, Decision, make_allocator
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import ElevatorState, Request
from elevator.errors import InvalidInputError, SimulationError, UnknownElevatorError
from elevator.sim.engine import SimulationEngine
from tests.sim_fixtures import SpyAllocator, example_config, simulate, tiny_config

R1 = Request("R1", 3100, 0, 7)
R2 = Request("R2", 9850, 0, 12)


def cells(result_rows) -> list[tuple[str, int, str, str, int]]:
    return [(r.request_id, r.time_ms, r.elevator_id, r.event, r.floor) for r in result_rows]


class CallOrderTest(unittest.TestCase):
    def test_choose_commit_then_state_messages_at_annex_b_moments(self) -> None:
        result, spy = simulate(example_config(std_zero=True), [R1], "cost")
        self.assertEqual(spy.calls[:2], ["choose:R1", "commit:R1:E1"])
        # Doors open at 0, departure, doors open at 7, idle: exactly four messages for one trip.
        self.assertEqual([(s.time_ms, s.floor, s.queue) for s in spy.states], [(5100, 0, (0, 7)), (8800, 0, (7,)), (22217, 7, (7,)), (25917, 7, ())])
        self.assertEqual(result.state_messages, 4)

    def test_golden_run_has_nine_state_messages_and_no_mismatch(self) -> None:
        result, spy = simulate(example_config(std_zero=True), [R1, R2], "cost")
        self.assertEqual(result.state_messages, 9)  # E1: 4; E2: departure, open at 0, departure, open at 12, idle
        self.assertEqual(result.allocator_stats, {"queue_mismatches": 0, "persons_mismatches": 0})


class EqualTimeTest(unittest.TestCase):
    """R1 on E1: doors open at 5100, exchange ends at 6300 (CLOSE_START), closed at 8800."""

    def test_request_at_exchange_end_reopens_because_car_events_come_first(self) -> None:
        result, _ = simulate(example_config(std_zero=True), [R1, Request("R2", 6300, 0, 5)], "cost")
        self.assertIn(("R2", 8300, "E1", "PICKUP", 0), cells(result.rows))  # 6300 + 2000 reopening
        self.assertEqual(result.allocator_stats, {"queue_mismatches": 0, "persons_mismatches": 0})

    def test_request_just_before_exchange_end_boards_now(self) -> None:
        result, _ = simulate(example_config(std_zero=True), [R1, Request("R2", 6299, 0, 5)], "cost")
        self.assertIn(("R2", 6299, "E1", "PICKUP", 0), cells(result.rows))  # wait 0 (D21)
        self.assertEqual(result.allocator_stats, {"queue_mismatches": 0, "persons_mismatches": 0})

    def test_retry_is_handled_before_a_new_request_at_the_same_time(self) -> None:
        # Tiny capacity (std 0): R3 is refused by the full car A, which departs at 3000.
        requests = [Request("R1", 0, 0, 3), Request("R2", 100, 0, 3), Request("R3", 200, 0, 3), Request("R4", 3000, 2, 4)]
        result, _ = simulate(tiny_config(std_zero=True), requests, "cost")
        assigns = [r.request_id for r in result.rows if r.event == "ASSIGN" and r.time_ms == 3000]
        self.assertEqual(assigns, ["R3-retry1", "R4"])

    def test_requests_at_equal_time_keep_file_order(self) -> None:
        result, _ = simulate(example_config(), [Request("B", 1000, 0, 3), Request("A", 1000, 0, 4)], "round_robin")
        self.assertEqual([r.request_id for r in result.rows if r.event == "ASSIGN"], ["B", "A"])


class _BadAllocator(Allocator):
    """Always answers E2, which does not serve floor 7 (or an unknown car)."""

    name = "bad"

    def __init__(self, answer: str) -> None:
        self.answer = answer

    def configure(self, config: BuildingConfig) -> None:
        pass

    def on_state(self, state: ElevatorState) -> None:
        pass

    def choose(self, request: Request) -> Decision:
        return Decision(request.request_id, self.answer, False, ())

    def commit(self, request: Request, elevator_id: str) -> None:
        pass

    def stats(self) -> dict:
        return {}


class InvalidDecisionTest(unittest.TestCase):
    def test_car_not_serving_the_trip_is_a_simulation_error(self) -> None:
        for answer in ("E2", "E9"):
            with self.subTest(answer=answer):
                engine = SimulationEngine(example_config(), _BadAllocator(answer))
                engine.load_requests([R1])
                with self.assertRaises(SimulationError):
                    engine.run_to_completion()
                self.assertEqual(engine.rows, ())  # no ASSIGN row for a rejected decision


class LiveControlTest(unittest.TestCase):
    def _engine(self) -> tuple[SimulationEngine, SpyAllocator]:
        spy = SpyAllocator(make_allocator("cost"))
        return SimulationEngine(example_config(std_zero=True), spy), spy

    def test_live_request_and_run_until(self) -> None:
        engine, _ = self._engine()
        engine.run_until(2000)
        self.assertEqual(engine.now_ms, 2000)
        engine.add_request(Request("L1", 3100, 0, 7))
        engine.run_until(5100)
        self.assertEqual([r.event for r in engine.rows], ["ASSIGN", "PICKUP"])
        snapshot = engine.snapshot()
        self.assertEqual(snapshot.now_ms, 5100)
        self.assertEqual(snapshot.cars[0].doors, "open")
        self.assertEqual(snapshot.last_decision.elevator_id, "E1")
        self.assertEqual(snapshot.delivered, 0)
        result = engine.run_to_completion()
        self.assertEqual(result.metrics.passengers, 1)

    def test_invalid_live_requests_are_refused_with_every_issue(self) -> None:
        engine, _ = self._engine()
        engine.add_request(Request("L1", 3100, 0, 7))
        engine.run_until(4000)
        with self.assertRaises(InvalidInputError) as caught:
            engine.add_request(Request("L1", 1000, 1, 12))  # in the past and duplicate ID
        paths = [issue.path for issue in caught.exception.issues]
        self.assertIn("time_s", paths)
        self.assertIn("request_id", paths)

    def test_snapshot_lists_waiting_passengers(self) -> None:
        engine, _ = self._engine()
        engine.add_request(Request("L1", 1000, 5, 7))
        engine.run_until(1000)
        self.assertEqual([p.passenger_id for p in engine.snapshot().waiting], ["L1"])

    def test_hold_door(self) -> None:
        engine, _ = self._engine()
        self.assertIn("not open", engine.hold_door("E1"))
        engine.add_request(Request("L1", 3100, 0, 7))
        engine.run_until(5500)
        self.assertIn("5 s", engine.hold_door("E1"))
        result = engine.run_to_completion()
        self.assertEqual(result.rows[-1].time_ms, 22217 + 5000)
        with self.assertRaises(UnknownElevatorError):
            engine.hold_door("E9")


if __name__ == "__main__":
    unittest.main()
