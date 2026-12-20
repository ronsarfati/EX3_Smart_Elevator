"""T12 full-car scenario on ``configs/tiny_capacity.config.json`` (D8, D17, R54).

Two cars of capacity 1 (A at floor 0, B at floor 5), std = 0, three passengers 0 -> 3 at 0.0, 0.1, 0.2 s.
Hand derivation (travel_ms[3] = 5000, travel_ms[5] = 7000, doors 1 s, boarding 1 s):
- R1 -> A (cost 9000). R2: A would be over capacity, so B (the only car with room, D17).
- R3: both cars would be over capacity (overflow): cost A 10800 < B 17900 -> A.
- A opens at 1.0: R1 boards, R3 is refused; A departs at 3.0 -> ``R3-retry1`` at 3.000, sent to A
  (B is still full): A drops R1 at 9.0, comes back to 0 (17.0) and delivers R3 at 25.0.
- R3's total is 25.0 - 0.2 = 24.8 s, counted from its *first* ASSIGN (D8), not from 3.0.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from elevator.cli import main
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import Request
from elevator.files.message_log import MessageLog
from tests.sim_fixtures import TINY_CONFIG, load_raw, simulate, without_std

EXPECTED_OUTPUT = (
    "request_id,time_s,src,dst,elevator_id,event,floor\n"
    "R1,0.000,0,3,A,ASSIGN,0\n"
    "R2,0.100,0,3,B,ASSIGN,0\n"
    "R3,0.200,0,3,A,ASSIGN,0\n"
    "R1,1.000,0,3,A,PICKUP,0\n"
    "R3-retry1,3.000,0,3,A,ASSIGN,0\n"
    "R2,8.100,0,3,B,PICKUP,0\n"
    "R1,9.000,0,3,A,DROPOFF,3\n"
    "R2,16.100,0,3,B,DROPOFF,3\n"
    "R3-retry1,17.000,0,3,A,PICKUP,0\n"
    "R3-retry1,25.000,0,3,A,DROPOFF,3\n"
)


class OverflowScenarioTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.config = tmp / "tiny_std0.config.json"
        self.config.write_text(json.dumps(without_std(load_raw(TINY_CONFIG))), encoding="utf-8")
        self.requests = tmp / "requests.csv"
        self.requests.write_text("request_id,time_s,src,dst\nR1,0.000,0,3\nR2,0.100,0,3\nR3,0.200,0,3\n", encoding="utf-8")
        self.out = tmp / "output.csv"
        self.log = tmp / "messages.jsonl"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = main(["run", "--config", str(self.config), "--requests", str(self.requests), "--out", str(self.out), "--log", str(self.log)])
        self.assertEqual(code, 0)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rows_with_retry_id(self) -> None:
        self.assertEqual(self.out.read_text(encoding="utf-8"), EXPECTED_OUTPUT)

    def test_totals_counted_from_first_assign(self) -> None:
        metrics = json.loads((self.out.parent / "metrics.json").read_text(encoding="utf-8"))
        self.assertEqual(metrics["retries"], 1)
        self.assertEqual(metrics["passengers"], 3)
        self.assertEqual(metrics["max_total_s"], 24.8)  # R3: 25.0 - 0.2
        self.assertAlmostEqual(metrics["mean_total_s"], (9.0 + 16.0 + 24.8) / 3)
        self.assertAlmostEqual(metrics["mean_wait_s"], (1.0 + 8.0 + 16.8) / 3)
        self.assertEqual(metrics["allocator_stats"], {"queue_mismatches": 0, "persons_mismatches": 0})

    def test_overflow_flag_and_costs(self) -> None:
        decisions = {line["request"]["request_id"]: line["decision"] for line in MessageLog.read(self.log) if line["type"] == "request"}
        self.assertFalse(decisions["R2"]["overflow"])
        self.assertEqual([c["capacity_ok"] for c in decisions["R2"]["cars"]], [False, True])
        self.assertTrue(decisions["R3"]["overflow"])
        self.assertEqual([c["cost_ms"] for c in decisions["R3"]["cars"]], [10800, 17900])
        self.assertFalse(decisions["R3-retry1"]["overflow"])
        self.assertEqual(decisions["R3-retry1"]["cars"][0]["queue"], [3, 0, 3])


class RandomOverflowTest(unittest.TestCase):
    def test_burst_on_the_real_tiny_config_produces_retries(self) -> None:
        # Six people call from the lobby within one second: two cars of capacity 1 must refuse some.
        config = BuildingConfig.from_wire(load_raw(TINY_CONFIG))
        requests = [Request(f"R{i + 1}", i * 200, 0, 1 + i % 5) for i in range(6)]
        result, _ = simulate(config, requests, "cost")
        retry_ids = sorted({r.request_id for r in result.rows if "-retry" in r.request_id})
        self.assertTrue(retry_ids)
        self.assertTrue(all(rid.split("-retry")[1].isdigit() and rid.count("-retry") == 1 for rid in retry_ids))
        self.assertEqual(result.metrics.passengers, 6)


if __name__ == "__main__":
    unittest.main()
