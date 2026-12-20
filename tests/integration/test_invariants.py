"""T12 invariants on random runs (design 12 T12, testing.md 2.2, R17, R48, R54, R60-R63, D8, D15, D24).

5 seeds x 3 methods x 2 traffic profiles on the contract example, plus the tiny-capacity building
where full cars and retries really happen.
"""

from __future__ import annotations

import unittest
from collections import defaultdict

from elevator.domain.config import BuildingConfig
from elevator.domain.messages import RETRY_SUFFIX, Request
from elevator.files.output_csv import OutputRow
from tests.sim_fixtures import example_config, generated_requests, simulate, tiny_config

SEEDS = (1, 2, 3, 4, 5)
METHODS = ("cost", "round_robin", "nearest")
PROFILES = ("up_peak", "interfloor")


class InvariantChecks(unittest.TestCase):
    """Checks shared by every run."""

    def check_run(self, config: BuildingConfig, requests: list[Request], method: str) -> None:
        result, spy = simulate(config, requests, method)
        rows = list(result.rows)
        capacity = {spec.id: spec.capacity for spec in config.elevators}
        self._rows_sorted(rows)
        self._floors_and_columns(rows, requests)
        self._three_rows_or_abandoned(rows)
        self._everyone_delivered_with_valid_times(rows, requests)
        self._occupancy_within_capacity(rows, capacity)
        for state in spy.states:
            self.assertLessEqual(state.persons, capacity[state.elevator_id], state)
        self.assertEqual(result.metrics.passengers, len(requests))

    def _rows_sorted(self, rows: list[OutputRow]) -> None:
        times = [row.time_ms for row in rows]
        self.assertEqual(times, sorted(times), "rows must be sorted by time (D24)")

    def _floors_and_columns(self, rows: list[OutputRow], requests: list[Request]) -> None:
        trips = {r.request_id: (r.src, r.dst) for r in requests}
        for row in rows:
            base = RETRY_SUFFIX.sub("", row.request_id)
            self.assertEqual((row.src, row.dst), trips[base], row)
            expected_floor = row.dst if row.event == "DROPOFF" else row.src
            self.assertEqual(row.floor, expected_floor, row)  # R62

    def _three_rows_or_abandoned(self, rows: list[OutputRow]) -> None:
        events: dict[str, list[str]] = defaultdict(list)
        cars: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            events[row.request_id].append(row.event)
            cars[row.request_id].add(row.elevator_id)
        for request_id, seen in events.items():
            if seen == ["ASSIGN"]:
                # Abandoned ID (D8): a retry with the next number must exist.
                match = RETRY_SUFFIX.search(request_id)
                base = RETRY_SUFFIX.sub("", request_id)
                n = int(match.group(0)[len("-retry"):]) if match else 0
                self.assertIn(f"{base}-retry{n + 1}", events, request_id)
            else:
                self.assertEqual(seen, ["ASSIGN", "PICKUP", "DROPOFF"], request_id)
                self.assertEqual(len(cars[request_id]), 1, request_id)  # one final car per request (R56)

    def _everyone_delivered_with_valid_times(self, rows: list[OutputRow], requests: list[Request]) -> None:
        first_assign: dict[str, int] = {}
        pickup: dict[str, int] = {}
        dropoff: dict[str, int] = {}
        for row in rows:
            base = RETRY_SUFFIX.sub("", row.request_id)
            if row.event == "ASSIGN":
                first_assign.setdefault(base, row.time_ms)
            elif row.event == "PICKUP":
                pickup[base] = row.time_ms
            else:
                self.assertNotIn(base, dropoff, "delivered twice")
                dropoff[base] = row.time_ms
        for request in requests:
            pid = request.request_id
            self.assertIn(pid, dropoff, f"{pid} never delivered")
            self.assertEqual(first_assign[pid], request.time_ms)  # online: assigned when it calls (R3)
            self.assertGreaterEqual(pickup[pid] - first_assign[pid], 0, pid)  # wait >= 0 (R63)
            self.assertGreater(dropoff[pid] - pickup[pid], 0, pid)  # ride > 0

    def _occupancy_within_capacity(self, rows: list[OutputRow], capacity: dict[str, int]) -> None:
        inside: dict[str, int] = defaultdict(int)
        for row in rows:  # rows are in occurrence order: exits come before entries at a stop
            if row.event == "PICKUP":
                inside[row.elevator_id] += 1
                self.assertLessEqual(inside[row.elevator_id], capacity[row.elevator_id], row)
            elif row.event == "DROPOFF":
                inside[row.elevator_id] -= 1
                self.assertGreaterEqual(inside[row.elevator_id], 0, row)
        self.assertTrue(all(count == 0 for count in inside.values()))


class ExampleBuildingInvariantsTest(InvariantChecks):
    def test_five_seeds_three_methods_two_profiles(self) -> None:
        for profile in PROFILES:
            for seed in SEEDS:
                config = example_config().with_seed(seed)
                requests = generated_requests(config, profile, num_requests=60, duration_s=300.0)
                for method in METHODS:
                    with self.subTest(profile=profile, seed=seed, method=method):
                        self.check_run(config, requests, method)


class TinyCapacityInvariantsTest(InvariantChecks):
    def test_full_cars_and_retries_keep_every_invariant(self) -> None:
        retries = 0
        for seed in SEEDS:
            config = tiny_config().with_seed(seed)
            requests = generated_requests(config, "lunch", num_requests=30, duration_s=60.0)
            for method in METHODS:
                with self.subTest(seed=seed, method=method):
                    self.check_run(config, requests, method)
                    retries += simulate(config, requests, method)[0].metrics.retries
        self.assertGreater(retries, 0, "the tiny-capacity runs must exercise retries")


class ModelMatchesSimulatorTest(unittest.TestCase):
    """With every std at 0, the allocator's model is never surprised by a state report (D15)."""

    def test_no_queue_or_persons_mismatch(self) -> None:
        cases = [(example_config(std_zero=True), profile, 60, 300.0) for profile in PROFILES]
        cases.append((tiny_config(std_zero=True), "lunch", 30, 60.0))
        for base, profile, count, duration in cases:
            for seed in SEEDS:
                config = base.with_seed(seed)
                requests = generated_requests(config, profile, count, duration)
                for method in METHODS:
                    with self.subTest(building=config.name, profile=profile, seed=seed, method=method):
                        result, _ = simulate(config, requests, method)
                        self.assertEqual(result.allocator_stats, {"queue_mismatches": 0, "persons_mismatches": 0})


class ReproducibilityTest(unittest.TestCase):
    def test_same_seed_same_output_other_seed_other_boarding(self) -> None:
        config = example_config().with_seed(11)
        requests = generated_requests(config, "lunch", 40, 300.0)
        first, _ = simulate(config, requests, "cost")
        second, _ = simulate(config, requests, "cost")
        self.assertEqual(first.rows, second.rows)
        self.assertEqual(first.metrics, second.metrics)
        other, _ = simulate(config.with_seed(12), requests, "cost")  # same requests, other boarding draws
        self.assertNotEqual(first.rows, other.rows)


if __name__ == "__main__":
    unittest.main()
