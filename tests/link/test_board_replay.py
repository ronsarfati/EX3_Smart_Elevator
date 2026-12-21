"""T21: the real board takes exactly the decisions of the Python core (design 12 T21, R23-R25, D10, D30).

Skipped unless ``ESP_ADDR`` names a board or a fake ESP, e.g. (Mac joined to the board's WiFi):

    ESP_ADDR=192.168.4.1 python3 -m unittest tests.link.test_board_replay -v

``ESP_ADDR=127.0.0.1:<port>`` runs the same tests against ``python3 -m elevator fake-esp --port <port>``.
1. Recorded sequences (``RecordingAllocator``) replay on ``PythonCoreDriver`` and ``BoardDriver`` with
   zero difference in any decision (car, overflow, every car's cost, distance, arrival and queue).
2. ``run --esp`` on a small generated scenario writes an ``output.csv`` identical to the local run,
   with 0 mismatches with the parallel PC copy; the mean round trip is printed.
3. Fallback when the board is unplugged during a run: manual, only with ``ESP_UNPLUG_TEST=1``.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from elevator.cli import main
from elevator.files.config_validator import load_config
from elevator.files.requests_csv import RequestsCsvWriter
from elevator.files.traffic import TrafficSettings
from elevator.gen.generator import RequestGenerator
from elevator.remote.esp_link import HttpEspLink
from elevator.remote.replay import BoardDriver, PythonCoreDriver, SequenceReplayer
from tests import EXAMPLE_CONFIG
from tests.equivalence.cpp_support import named_configs, record_run, traffic_files

ESP_ADDR = os.environ.get("ESP_ADDR", "").strip()
UNPLUG = os.environ.get("ESP_UNPLUG_TEST") == "1"
NO_BOARD_REASON = "ESP_ADDR not set: board tests skipped (e.g. ESP_ADDR=192.168.4.1, or 127.0.0.1:<port> of fake-esp)"

# Small enough for a WiFi link (one HTTP exchange per state, two per request), but every method is covered.
REPLAY_CASES = (
    ("example", "up_peak_light", "cost"),
    ("example", "lunch_light", "round_robin"),
    ("example", "down_peak_light", "nearest"),
    ("skip_floors", "interfloor_light", "cost"),
)
RUN_SEED = 42
RUN_TRAFFIC = TrafficSettings(profile="up_peak", duration_s=600.0, num_requests=50)
UNPLUG_TRAFFIC = TrafficSettings(profile="lunch", duration_s=1800.0, num_requests=300)


def report(line: str) -> None:
    """Results meant for the person running the test (stderr, next to unittest's own output)."""
    print(f"\n[board] {line}", file=sys.stderr)


@unittest.skipUnless(ESP_ADDR, NO_BOARD_REASON)
class BoardReplayTest(unittest.TestCase):
    """(1) Recorded sequences: Python core versus board, decision by decision."""

    def test_recorded_sequences_have_zero_difference(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        configs, traffic = named_configs(), traffic_files()
        for config_name, traffic_name, method in REPLAY_CASES:
            with self.subTest(config=config_name, traffic=traffic_name, method=method):
                lines, _ = record_run(configs[config_name], traffic[traffic_name], method, RUN_SEED,
                                      tmp / "messages.jsonl")
                board = BoardDriver(HttpEspLink(ESP_ADDR))
                result = SequenceReplayer(PythonCoreDriver(), board).replay(lines)
                self.assertTrue(result.ok, result.first_difference)
                self.assertEqual(result.steps, len(lines))
                self.assertGreater(result.decisions, 0)
                rtt = board.round_trips_ms
                report(f"{config_name}/{traffic_name}/{method}: {result.decisions} decisions identical, "
                       f"POST /request round trip mean {sum(rtt) / len(rtt):.1f} ms, max {max(rtt):.1f} ms")


class _RunCase(unittest.TestCase):
    """Generates a requests.csv and runs the ``run`` command in a temporary folder."""

    traffic = RUN_TRAFFIC

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = load_config(EXAMPLE_CONFIG).with_seed(RUN_SEED)
        self.requests_path = self.tmp / "requests.csv"
        RequestsCsvWriter().write(self.requests_path, RequestGenerator(config, self.traffic).generate())

    def run_cli(self, *extra: str, out: str) -> tuple[int, str, Path]:
        out_path = self.tmp / out / "output.csv"
        argv = ["run", "--config", str(EXAMPLE_CONFIG), "--requests", str(self.requests_path),
                "--seed", str(RUN_SEED), "--out", str(out_path), *extra]
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            code = main(argv)
        return code, captured.getvalue(), out_path

    def assert_same_output_as_local(self, esp_out: Path) -> dict:
        """Local run with the same inputs; returns the ESP run's allocator stats from metrics.json."""
        code, text, local_out = self.run_cli(out="local")
        self.assertEqual(code, 0, text)
        self.assertEqual(esp_out.read_text(encoding="utf-8"), local_out.read_text(encoding="utf-8"))
        return json.loads((esp_out.parent / "metrics.json").read_text(encoding="utf-8"))["allocator_stats"]


@unittest.skipUnless(ESP_ADDR, NO_BOARD_REASON)
class BoardRunTest(_RunCase):
    """(2) ``run --esp``: every decision from the board, same output.csv as the PC alone."""

    def test_run_esp_output_identical_to_local_run(self) -> None:
        code, text, esp_out = self.run_cli("--esp", ESP_ADDR, out="esp")
        self.assertEqual(code, 0, text)
        stats = self.assert_same_output_as_local(esp_out)
        self.assertEqual((stats["mode"], stats["mismatches"]), ("esp", 0), text)
        self.assertEqual(stats["answers"], RUN_TRAFFIC.num_requests)
        self.assertIsNotNone(stats["rtt_ms_mean"])
        report(f"run --esp {ESP_ADDR}: {stats['answers']} answers, 0 mismatches, output.csv identical, "
               f"round trip mean {stats['rtt_ms_mean']:.1f} ms, max {stats['rtt_ms_max']:.1f} ms")


@unittest.skipUnless(ESP_ADDR and UNPLUG, "manual fallback test: set ESP_ADDR and ESP_UNPLUG_TEST=1, "
                                          "then unplug the board while the run is going")
class BoardUnplugTest(_RunCase):
    """(3) Manual: unplug the board during the run; the PC copy takes over and the run completes (D10)."""

    traffic = UNPLUG_TRAFFIC

    def test_unplugged_board_falls_back_to_pc(self) -> None:
        report(f"UNPLUG THE BOARD NOW: {UNPLUG_TRAFFIC.num_requests} requests are being sent to {ESP_ADDR}")
        code, text, esp_out = self.run_cli("--esp", ESP_ADDR, out="esp")
        self.assertEqual(code, 0, text)
        self.assertIn("PC fallback", text, "the board answered every request: unplug it earlier")
        # The PC copy agreed with the board until the fallback, so the output is still the local one.
        stats = self.assert_same_output_as_local(esp_out)
        self.assertEqual(stats["mode"], "pc_fallback")
        report(f"fallback after {stats['answers']} answers: {stats['fallback_reason']}")


if __name__ == "__main__":
    unittest.main()
