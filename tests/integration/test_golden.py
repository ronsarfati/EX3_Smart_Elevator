"""T12 golden test (design 2.15, D30): the contract example, std = 0, byte-exact ``output.csv``.

Hand derivation (annex B): R1 3.100 + door opening 2.0 = 5.100; + boarding 1.2 + closing 2.5
+ 7 floors 11.417 + opening 2.0 = 22.217. R2 on E2: departs 9.850 from 10, 10 floors 11.333,
opening 1.8 = 22.983; + boarding 1.0 + closing 2.2 + 12 floors 13.000 + opening 1.8 = 40.983.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from elevator.cli import main
from elevator.files.message_log import MessageLog
from tests import EXAMPLE_CONFIG
from tests.sim_fixtures import load_raw, without_std

REQUESTS = "request_id,time_s,src,dst\nR1,3.10,0,7\nR2,9.85,0,12\n"

GOLDEN_OUTPUT = (
    "request_id,time_s,src,dst,elevator_id,event,floor\n"
    "R1,3.100,0,7,E1,ASSIGN,0\n"
    "R1,5.100,0,7,E1,PICKUP,0\n"
    "R2,9.850,0,12,E2,ASSIGN,0\n"
    "R1,22.217,0,7,E1,DROPOFF,7\n"
    "R2,22.983,0,12,E2,PICKUP,0\n"
    "R2,40.983,0,12,E2,DROPOFF,12\n"
)


def run_quietly(*args: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(list(args))
    return code, out.getvalue()


class GoldenTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.config = self.tmp / "example_std0.config.json"
        self.config.write_text(json.dumps(without_std(load_raw(EXAMPLE_CONFIG))), encoding="utf-8")
        self.requests = self.tmp / "requests.csv"
        self.requests.write_text(REQUESTS, encoding="utf-8")
        self.out = self.tmp / "results" / "output.csv"
        self.log = self.tmp / "results" / "messages.jsonl"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, method: str = "cost") -> int:
        code, _ = run_quietly(
            "run", "--config", str(self.config), "--requests", str(self.requests),
            "--method", method, "--out", str(self.out), "--log", str(self.log),
        )
        return code

    def test_output_csv_is_byte_exact(self) -> None:
        self.assertEqual(self._run(), 0)
        self.assertEqual(self.out.read_bytes(), GOLDEN_OUTPUT.encode("utf-8"))

    def test_decision_costs_and_queues(self) -> None:
        self.assertEqual(self._run(), 0)
        decisions = [line["decision"] for line in MessageLog.read(self.log) if line["type"] == "request"]
        r1, r2 = decisions
        self.assertEqual(r1["elevator_id"], "E1")
        self.assertEqual((r1["cars"][0]["cost_ms"], r1["cars"][0]["arrival_ms"]), (19117, 22217))
        self.assertFalse(r1["cars"][1]["eligible"])
        self.assertEqual((r2["cars"][0]["cost_ms"], r2["cars"][0]["queue"]), (52851, [7, 0, 12]))
        self.assertEqual((r2["cars"][1]["cost_ms"], r2["cars"][1]["queue"]), (31133, [0, 12]))
        self.assertEqual(r2["elevator_id"], "E2")

    def test_metrics_json(self) -> None:
        self.assertEqual(self._run(), 0)
        metrics = json.loads((self.out.parent / "metrics.json").read_text(encoding="utf-8"))
        self.assertEqual(metrics["passengers"], 2)
        self.assertAlmostEqual(metrics["mean_total_s"], (19.117 + 31.133) / 2)
        self.assertEqual(metrics["max_total_s"], 31.133)
        self.assertEqual(metrics["stops"], 4)
        self.assertEqual(metrics["retries"], 0)
        self.assertEqual(metrics["state_messages"], 9)
        self.assertEqual(metrics["allocator_stats"], {"queue_mismatches": 0, "persons_mismatches": 0})
        self.assertEqual((metrics["method"], metrics["seed"]), ("cost", 42))

    def test_log_has_the_three_line_types_in_call_order(self) -> None:
        self.assertEqual(self._run(), 0)
        types = [line["type"] for line in MessageLog.read(self.log)]
        self.assertEqual(types[0], "config")
        self.assertEqual(types[1], "request")  # R1 at 3.100, before any state message
        self.assertEqual(types.count("request"), 2)
        self.assertEqual(types.count("state"), 9)

    def test_r1_pickup_with_the_unchanged_contract_example(self) -> None:
        # Random boarding (std 0.3) changes the drop-off, not the pick-up at 5.100 (contract: 5.10).
        code, stdout = run_quietly("run", "--config", str(EXAMPLE_CONFIG), "--requests", str(self.requests), "--out", str(self.out))
        self.assertEqual(code, 0)
        lines = self.out.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[2], "R1,5.100,0,7,E1,PICKUP,0")
        self.assertIn("passengers 2", stdout)

    def test_unreachable_esp_falls_back_to_the_pc(self) -> None:
        # Nothing listens on port 9: the connection is refused at once, the PC takes over (D10), the run completes.
        code, stdout = run_quietly("run", "--config", str(self.config), "--requests", str(self.requests), "--esp", "127.0.0.1:9", "--out", str(self.out))
        self.assertEqual(code, 0)
        self.assertTrue(self.out.exists())
        self.assertIn("PC fallback", stdout)

    def test_invalid_requests_file_exits_2(self) -> None:
        self.requests.write_text("request_id,time_s,src,dst\nR1,3.10,0,0\n", encoding="utf-8")
        self.assertEqual(self._run(), 2)


if __name__ == "__main__":
    unittest.main()
