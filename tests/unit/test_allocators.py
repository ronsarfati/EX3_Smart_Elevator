"""T9 acceptance tests: fleet model, capacity filter, the three allocators, recording (design 2.7, 2.8, 7.1, 7.4)."""

import tempfile
import unittest
from pathlib import Path

from elevator.core.allocators import (
    CostAllocator,
    Decision,
    FleetAllocator,
    NearestAllocator,
    RoundRobinAllocator,
    make_allocator,
)
from elevator.core.fleet import FleetModel
from elevator.core.recording import RecordingAllocator
from elevator.domain.config import BuildingConfig
from elevator.errors import ElevatorError, NoEligibleCarError, NotConfiguredError, UnknownElevatorError
from elevator.files.message_log import MessageLog
from tests.unit.core_fixtures import (
    R1,
    R1_DEPARTURE,
    R1_DOORS_OPEN_AT_0,
    R2,
    config_with,
    example_config,
    request,
    state,
)


def configured(allocator: FleetAllocator, config: BuildingConfig) -> FleetAllocator:
    allocator.configure(config)
    return allocator


def three_identical_cars() -> BuildingConfig:
    """Three copies of the example's E1, all idle at floor 0."""
    return config_with([{"id": "E1"}, {"id": "E2"}, {"id": "E3"}])


def golden_until_r2(allocator: FleetAllocator) -> FleetAllocator:
    """Example config, R1 chosen and committed, E1's two state reports applied (design 2.15)."""
    allocator.configure(example_config())
    decision = allocator.choose(R1)
    allocator.commit(R1, decision.elevator_id)
    allocator.on_state(R1_DOORS_OPEN_AT_0)
    allocator.on_state(R1_DEPARTURE)
    return allocator


class GoldenDecisionTest(unittest.TestCase):
    def test_cost_decision_wire_equals_design_7_1(self) -> None:
        allocator = golden_until_r2(CostAllocator())
        decision = allocator.choose(R2)
        self.assertEqual(
            decision.to_wire(),
            {"request_id": "R2", "elevator_id": "E2", "overflow": False,
             "cars": [{"elevator_id": "E1", "eligible": True, "capacity_ok": True, "cost_ms": 52851, "distance": 1,
                       "arrival_ms": 62701, "queue": [7, 0, 12]},
                      {"elevator_id": "E2", "eligible": True, "capacity_ok": True, "cost_ms": 31133, "distance": 10,
                       "arrival_ms": 40983, "queue": [0, 12]}]},
        )
        self.assertEqual(decision.source, "pc")

    def test_r1_only_e1_eligible(self) -> None:
        allocator = configured(CostAllocator(), example_config())
        decision = allocator.choose(R1)
        self.assertEqual(decision.elevator_id, "E1")
        self.assertEqual(decision.evaluations[0].cost_ms, 19117)
        self.assertFalse(decision.evaluations[1].eligible)

    def test_nearest_uses_p_of_a_moving_car(self) -> None:
        # E1 moving 0 -> 7 since 8.800 can still stop at floor 1 at 9.850: distance 1 < 10 (E2 at 10).
        self.assertEqual(golden_until_r2(NearestAllocator()).choose(R2).elevator_id, "E1")

    def test_round_robin_after_e1_picks_e2(self) -> None:
        self.assertEqual(golden_until_r2(RoundRobinAllocator()).choose(R2).elevator_id, "E2")


class CapacityFilterTest(unittest.TestCase):
    """D17: the same filter for all three methods."""

    def test_full_plan_excluded(self) -> None:
        config = config_with([{"id": "E1", "max_persons": 1}, {"id": "E2"}])
        allocator = configured(NearestAllocator(), config)
        allocator.commit(request("A", 1000, 0, 5), "E1")
        decision = allocator.choose(request("B", 1500, 0, 5))
        e1, e2 = decision.evaluations
        self.assertFalse(e1.capacity_ok)  # A and B would both ride from 0: 2 > 1
        self.assertTrue(e2.capacity_ok)
        self.assertEqual(e1.distance, e2.distance)  # without the filter, nearest would pick E1 (tie)
        self.assertEqual(decision.elevator_id, "E2")
        self.assertFalse(decision.overflow)

    def test_overflow_when_every_eligible_car_is_full(self) -> None:
        config = config_with([{"id": "E1", "max_persons": 1}, {"id": "E2", "max_persons": 1}])
        allocator = configured(CostAllocator(), config)
        allocator.commit(request("A", 1000, 0, 5), "E1")
        allocator.commit(request("C", 1000, 0, 5), "E2")
        decision = allocator.choose(request("B", 1500, 0, 5))
        self.assertTrue(decision.overflow)
        self.assertEqual([e.capacity_ok for e in decision.evaluations], [False, False])
        candidates, overflow = allocator.fleet.candidates(decision.evaluations)
        self.assertEqual([c.elevator_id for c in candidates], ["E1", "E2"])
        self.assertTrue(overflow)

    def test_no_eligible_car(self) -> None:
        config = config_with([{"id": "E1", "floors": [0, 1, 2]}, {"id": "E2", "floors": [0, 1, 2]}])
        allocator = configured(CostAllocator(), config)
        with self.assertRaises(NoEligibleCarError):
            allocator.choose(request("X", 0, 0, 10))


class TieAndMethodRulesTest(unittest.TestCase):
    def test_ties_go_to_configuration_order(self) -> None:
        for allocator in (CostAllocator(), NearestAllocator(), RoundRobinAllocator()):
            with self.subTest(method=allocator.name):
                configured(allocator, three_identical_cars())
                decision = allocator.choose(request("X", 0, 0, 5))
                self.assertEqual(len({e.cost_ms for e in decision.evaluations}), 1)  # a real tie
                self.assertEqual(decision.elevator_id, "E1")

    def test_round_robin_cycles(self) -> None:
        allocator = configured(RoundRobinAllocator(), three_identical_cars())
        chosen = []
        for i in range(5):
            r = request(f"R{i}", 1000 * i, 0, 5)
            chosen.append(allocator.choose(r).elevator_id)
            allocator.commit(r, chosen[-1])
        self.assertEqual(chosen, ["E1", "E2", "E3", "E1", "E2"])

    def test_round_robin_skips_cars_not_allowed(self) -> None:
        # Example: only E1 serves 7, both serve 0 and 12.
        allocator = configured(RoundRobinAllocator(), example_config())
        chosen = []
        for r in (request("A", 0, 0, 7), request("B", 100, 0, 12), request("C", 200, 0, 7), request("D", 300, 0, 12)):
            chosen.append(allocator.choose(r).elevator_id)
            allocator.commit(r, chosen[-1])
        self.assertEqual(chosen, ["E1", "E2", "E1", "E2"])

    def test_round_robin_follows_commits_of_another_car(self) -> None:
        allocator = configured(RoundRobinAllocator(), three_identical_cars())
        first = request("A", 0, 0, 5)
        self.assertEqual(allocator.choose(first).elevator_id, "E1")
        allocator.commit(first, "E3")  # e.g. the ESP chose E3 (D10)
        second = request("B", 100, 0, 5)
        self.assertEqual(allocator.choose(second).elevator_id, "E1")  # nothing after E3: wrap around
        allocator.commit(second, "E2")
        self.assertEqual(allocator.choose(request("C", 200, 0, 5)).elevator_id, "E3")

    def test_configure_resets_round_robin(self) -> None:
        allocator = configured(RoundRobinAllocator(), three_identical_cars())
        r = request("A", 0, 0, 5)
        allocator.commit(r, allocator.choose(r).elevator_id)
        allocator.configure(three_identical_cars())
        self.assertEqual(allocator.choose(request("B", 0, 0, 5)).elevator_id, "E1")

    def test_choose_twice_gives_same_decision_and_changes_nothing(self) -> None:
        for method in ("cost", "round_robin", "nearest"):
            with self.subTest(method=method):
                allocator = golden_until_r2(make_allocator(method))
                before = allocator.fleet.snapshot()
                first = allocator.choose(R2)
                second = allocator.choose(R2)
                self.assertEqual(first, second)
                self.assertEqual(allocator.fleet.snapshot(), before)


class FleetModelTest(unittest.TestCase):
    def test_commit_to_car_not_serving_trip_rejected(self) -> None:
        fleet = FleetModel(example_config())
        with self.assertRaises(UnknownElevatorError):
            fleet.assign(R1, "E2")  # E2 does not serve floor 7 (R71)
        with self.assertRaises(UnknownElevatorError):
            fleet.assign(R1, "E9")

    def test_state_for_unknown_car_rejected(self) -> None:
        with self.assertRaises(UnknownElevatorError):
            FleetModel(example_config()).apply_state(state("E9", 0, 0, ()))

    def test_tables_snapshot_and_stats(self) -> None:
        fleet = FleetModel(example_config())
        tables = fleet.tables()
        self.assertEqual([t["elevator_id"] for t in tables], ["E1", "E2"])
        self.assertEqual(tables[0]["travel_ms"][7], 11417)
        self.assertEqual(tables[1]["travel_ms"][10], 11333)
        self.assertEqual([s["phase"] for s in fleet.snapshot()], ["IDLE", "IDLE"])
        self.assertEqual(fleet.stats(), {"queue_mismatches": 0, "persons_mismatches": 0})

    def test_assignment_order_is_global(self) -> None:
        fleet = FleetModel(three_identical_cars())
        fleet.assign(request("A", 0, 3, 5), "E2")
        fleet.assign(request("B", 0, 3, 5), "E1")
        self.assertEqual(fleet.car("E2").waiting[0].seq, 0)
        self.assertEqual(fleet.car("E1").waiting[0].seq, 1)


class AllocatorInterfaceTest(unittest.TestCase):
    def test_not_configured(self) -> None:
        allocator = CostAllocator()
        with self.assertRaises(NotConfiguredError):
            allocator.choose(R1)
        with self.assertRaises(NotConfiguredError):
            allocator.stats()

    def test_make_allocator(self) -> None:
        self.assertIsInstance(make_allocator("cost"), CostAllocator)
        self.assertIsInstance(make_allocator("round_robin"), RoundRobinAllocator)
        self.assertIsInstance(make_allocator("nearest"), NearestAllocator)
        with self.assertRaises(ValueError):
            make_allocator("fcfs")

    def test_decision_source_checked(self) -> None:
        with self.assertRaises(ValueError):
            Decision("R1", "E1", False, (), source="cloud")


class RecordingAllocatorTest(unittest.TestCase):
    def test_writes_the_three_line_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "messages.jsonl"
            with MessageLog.open_for_write(path) as log:
                recorder = RecordingAllocator(CostAllocator(), log, "cost")
                recorder.configure(example_config())
                d1 = recorder.choose(R1)
                recorder.commit(R1, d1.elevator_id)
                recorder.on_state(R1_DOORS_OPEN_AT_0)
                recorder.on_state(R1_DEPARTURE)
                d2 = recorder.choose(R2)
                recorder.commit(R2, d2.elevator_id)
                self.assertEqual(recorder.name, "cost")
                self.assertEqual(recorder.stats(), {"queue_mismatches": 0, "persons_mismatches": 0})
            lines = MessageLog.read(path)
        self.assertEqual([line["type"] for line in lines], ["config", "request", "state", "state", "request"])
        self.assertEqual(lines[0]["method"], "cost")
        self.assertEqual(lines[0]["config"], example_config().raw)
        self.assertEqual(lines[1]["request"], R1.to_wire())
        self.assertEqual(lines[1]["committed"], "E1")
        self.assertEqual(lines[1]["decision"], d1.to_wire())
        self.assertEqual(lines[2]["state"], R1_DOORS_OPEN_AT_0.to_wire())
        self.assertEqual(lines[4]["committed"], "E2")
        self.assertEqual(lines[4]["decision"]["cars"][0]["cost_ms"], 52851)

    def test_records_committed_car_even_if_different_from_choice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "messages.jsonl"
            with MessageLog.open_for_write(path) as log:
                recorder = RecordingAllocator(CostAllocator(), log, "cost")
                recorder.configure(three_identical_cars())
                r = request("A", 0, 0, 5)
                self.assertEqual(recorder.choose(r).elevator_id, "E1")
                recorder.commit(r, "E3")
            line = MessageLog.read(path)[1]
        self.assertEqual((line["committed"], line["decision"]["elevator_id"]), ("E3", "E1"))

    def test_commit_without_choose_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with MessageLog.open_for_write(Path(tmp) / "m.jsonl") as log:
                recorder = RecordingAllocator(CostAllocator(), log, "cost")
                recorder.configure(example_config())
                with self.assertRaises(ElevatorError):
                    recorder.commit(R1, "E1")


if __name__ == "__main__":
    unittest.main()
