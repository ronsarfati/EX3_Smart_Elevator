"""T17: recorded message sequences replay with zero difference on Python and C++ (D1, D16, D30, design 6.4).

Each sequence is recorded by ``RecordingAllocator`` during a real simulated run, then replayed by
``SequenceReplayer``: motion tables, every decision (car, overflow, and per car cost, distance, arrival,
planned queue) and every car snapshot after every line must be equal.

Grid: 3 configurations (example, skip floors, tiny capacity) x traffic files x 3 methods x 3 seeds, plus
runs with the "door blocked" button. ``tiny_capacity`` uses only the light files: with the heavy files
(150 requests, two cars of capacity 1) the Python simulator itself stops with "refused more than 50 times"
(``SimulationError``), so no complete sequence can be recorded there.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from elevator.remote.replay import CppCoreDriver, PythonCoreDriver, ReplayReport, SequenceReplayer
from tests.equivalence.cpp_support import CppTestCase, named_configs, record_run, traffic_files

METHODS = ("cost", "round_robin", "nearest")
SEEDS = (101, 202, 303)


class RecordedSequencesTest(CppTestCase):
    """Replays the whole grid; every cell is a subtest so all differences are listed at once."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self._tmp.name) / "messages.jsonl"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def replay(self, lines: list[dict]) -> ReplayReport:
        return SequenceReplayer(PythonCoreDriver(), CppCoreDriver(self.process)).replay(lines)

    def test_grid_of_recorded_runs_has_zero_difference(self) -> None:
        totals = {"sequences": 0, "decisions": 0, "overflow": 0, "retries": 0, "states": 0}
        for config_name, raw in named_configs().items():
            for traffic_name, traffic in traffic_files().items():
                if config_name == "tiny_capacity" and not traffic_name.endswith("_light"):
                    continue  # see the module docstring
                for method in METHODS:
                    for seed in SEEDS:
                        with self.subTest(config=config_name, traffic=traffic_name, method=method, seed=seed):
                            lines, _ = record_run(raw, traffic, method, seed, self.log_path)
                            report = self.replay(lines)
                            self.assertTrue(report.ok, report.first_difference)
                            self.assertEqual(report.steps, len(lines))
                            self._count(lines, report, totals)
        # The grid must really exercise the rare paths, otherwise "zero difference" proves little.
        self.assertEqual(totals["sequences"], (8 + 8 + 4) * len(METHODS) * len(SEEDS))
        self.assertGreater(totals["decisions"], 10000)
        self.assertGreater(totals["states"], 10000)
        self.assertGreater(totals["overflow"], 0, "no overflow decision (D17) in the grid")
        self.assertGreater(totals["retries"], 0, "no retry request (D8) in the grid")

    def test_runs_with_door_blocked_button_have_zero_difference(self) -> None:
        traffic = traffic_files()["lunch_heavy"]
        for config_name in ("example", "skip_floors"):
            raw = named_configs()[config_name]
            for method in METHODS:
                with self.subTest(config=config_name, method=method):
                    lines, holds = record_run(raw, traffic, method, 7, self.log_path, hold_door_every_ms=2500)
                    self.assertGreater(holds, 0, "the door was never held: the scenario tests nothing")
                    report = self.replay(lines)
                    self.assertTrue(report.ok, report.first_difference)

    @staticmethod
    def _count(lines: list[dict], report: ReplayReport, totals: dict[str, int]) -> None:
        requests = [line for line in lines if line["type"] == "request"]
        totals["sequences"] += 1
        totals["decisions"] += report.decisions
        totals["states"] += sum(1 for line in lines if line["type"] == "state")
        totals["overflow"] += sum(1 for line in requests if line["decision"]["overflow"])
        totals["retries"] += sum(1 for line in requests if "-retry" in line["request"]["request_id"])


if __name__ == "__main__":
    unittest.main()
