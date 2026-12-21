"""T19 acceptance: ``HttpEspLink``, ``EspAllocator`` (D10 parallel copy, mismatches, fallback) and ``--esp``.

Every test talks to a real fake ESP over HTTP on an ephemeral port (``FakeEspCase``).
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import time
import unittest
from pathlib import Path

from elevator.cli import main
from elevator.core.allocators import make_allocator
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import Request
from elevator.errors import EspLinkError
from elevator.files.config_validator import load_config
from elevator.files.output_csv import OutputCsvWriter
from elevator.files.requests_csv import RequestsCsvWriter
from elevator.files.traffic import TrafficSettings
from elevator.gen.generator import RequestGenerator
from elevator.gui.scenarios import ScenarioCatalog
from elevator.gui.session import LiveSession
from elevator.remote.esp_allocator import EspAllocator
from elevator.remote.esp_link import HttpEspLink, normalize_address
from elevator.sim.engine import RunResult, SimulationEngine
from tests import EXAMPLE_CONFIG
from tests.link.link_support import FakeEspCase

TRAFFIC = TrafficSettings(profile="lunch", duration_s=300.0, num_requests=40)


def example_config(seed: int = 7) -> BuildingConfig:
    return load_config(EXAMPLE_CONFIG).with_seed(seed)


def requests_for(config: BuildingConfig) -> list[Request]:
    return RequestGenerator(config, TRAFFIC).generate()


def simulate(config: BuildingConfig, allocator, requests: list[Request]) -> RunResult:
    engine = SimulationEngine(config, allocator)
    engine.load_requests(requests)
    return engine.run_to_completion()


def csv_text(result: RunResult, folder: Path, name: str) -> str:
    path = folder / name
    OutputCsvWriter().write(path, result.rows)
    return path.read_text(encoding="utf-8")


class AddressTest(unittest.TestCase):
    def test_host_or_host_port(self) -> None:
        self.assertEqual(normalize_address("192.168.4.1"), "http://192.168.4.1")
        self.assertEqual(normalize_address("127.0.0.1:8080"), "http://127.0.0.1:8080")
        self.assertEqual(normalize_address("http://localhost:8080/"), "http://localhost:8080")

    def test_bad_addresses(self) -> None:
        for address in ("", "https://192.168.4.1", "192.168.4.1/request", "host:port", "http://"):
            with self.subTest(address), self.assertRaises(ValueError):
                normalize_address(address)


class LinkTest(FakeEspCase):
    def setUp(self) -> None:
        self.start_fake()

    def test_round_trip_and_status(self) -> None:
        config = example_config()
        link = HttpEspLink(self.address)
        link.post_config(config.raw, "cost")
        body, rtt_ms = link.post_request(Request("R1", 3100, 0, 7))
        self.assertEqual(body, {"request_id": "R1", "elevator_id": "E1"})
        self.assertGreater(rtt_ms, 0)
        self.assertEqual(link.get_status()["requests"], 1)

    def test_http_error_is_link_error(self) -> None:
        with self.assertRaises(EspLinkError):
            HttpEspLink(self.address).post_request(Request("R1", 3100, 0, 7))  # 409: not configured

    def test_no_server_is_link_error_after_retry(self) -> None:
        port = self.port
        self.fake.shutdown()
        started = time.perf_counter()
        with self.assertRaises(EspLinkError) as caught:
            HttpEspLink(f"127.0.0.1:{port}", timeout_s=0.2).get_status()
        self.assertIn("2 attempt(s)", str(caught.exception))
        self.assertLess(time.perf_counter() - started, 2.0)  # refused at once, no long wait


class EspAllocatorTest(FakeEspCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = example_config()
        self.requests = requests_for(self.config)
        self.log = io.StringIO()  # fallback messages, checked instead of printed

    def esp_allocator(self, method: str = "cost", remote_method: str | None = None, timeout_s: float = 1.0) -> EspAllocator:
        link = HttpEspLink(self.address, timeout_s=timeout_s)
        return EspAllocator(make_allocator(method), link, remote_method=remote_method, log=self.log)

    def test_same_method_identical_run_zero_mismatches(self) -> None:
        self.start_fake()
        allocator = self.esp_allocator()
        esp = simulate(self.config, allocator, self.requests)
        local = simulate(self.config, make_allocator("cost"), self.requests)
        self.assertEqual(csv_text(esp, self.tmp, "esp.csv"), csv_text(local, self.tmp, "local.csv"))
        stats = allocator.stats()
        self.assertEqual((allocator.mode, stats["mismatches"], stats["fallback_reason"]), ("esp", 0, None))
        self.assertEqual(stats["answers"], len([r for r in esp.rows if r.event == "ASSIGN"]))
        self.assertIsNotNone(stats["rtt_ms_mean"])
        self.assertGreaterEqual(stats["rtt_ms_max"], stats["rtt_ms_mean"])
        self.assertEqual(self.log.getvalue(), "")

    def test_other_method_on_esp_choices_followed_mismatches_counted(self) -> None:
        self.start_fake()
        allocator = self.esp_allocator("cost", remote_method="nearest")
        esp = simulate(self.config, allocator, self.requests)
        # The ESP decided everything with "nearest": the run is exactly a local "nearest" run.
        nearest = simulate(self.config, make_allocator("nearest"), self.requests)
        self.assertEqual(csv_text(esp, self.tmp, "esp.csv"), csv_text(nearest, self.tmp, "nearest.csv"))
        self.assertEqual(allocator.mode, "esp")
        self.assertGreater(allocator.stats()["mismatches"], 0)

    def test_decision_fields_when_following_the_esp(self) -> None:
        self.start_fake()
        allocator = self.esp_allocator("cost", remote_method="nearest")
        allocator.configure(self.config)
        # Only E1 serves floor 7, so both sides choose E1; the ESP's answer is followed and tagged.
        decision = allocator.choose(Request("R1", 3100, 0, 7))
        self.assertEqual((decision.source, decision.local_elevator_id), ("esp", "E1"))
        self.assertIsNotNone(decision.rtt_ms)

    def test_esp_stopped_mid_run_falls_back_and_completes(self) -> None:
        self.start_fake(stop_after=3)
        allocator = self.esp_allocator()
        result = simulate(self.config, allocator, self.requests)
        self.assertEqual(result.metrics.passengers, len(self.requests))  # everybody delivered
        stats = allocator.stats()
        self.assertEqual((allocator.mode, stats["answers"]), ("pc_fallback", 3))
        self.assertIsNotNone(stats["fallback_reason"])
        self.assertIn("takes over", self.log.getvalue())
        # Same method on both sides: following the ESP then the PC gives the same run as the PC alone.
        local = simulate(self.config, make_allocator("cost"), self.requests)
        self.assertEqual(csv_text(result, self.tmp, "esp.csv"), csv_text(local, self.tmp, "local.csv"))

    def test_slow_esp_falls_back_after_timeout_and_retry(self) -> None:
        self.start_fake(delay_ms=1500)
        allocator = self.esp_allocator()  # default D10 timeout: 1 s, one retry
        started = time.perf_counter()
        result = simulate(self.config, allocator, self.requests)
        elapsed = time.perf_counter() - started
        self.assertEqual(result.metrics.passengers, len(self.requests))
        self.assertEqual(allocator.mode, "pc_fallback")
        self.assertIn("configuration", allocator.fallback_reason or "")
        self.assertGreaterEqual(elapsed, 2.0)  # 1 s timeout + 1 s for the retry
        self.assertLess(elapsed, 10.0)  # then the PC answers at once: no wait per request

    def test_fallback_on_invalid_answer(self) -> None:
        self.start_fake()
        allocator = self.esp_allocator()
        allocator.configure(self.config)
        allocator.choose(Request("R1", 3100, 0, 7))
        allocator.commit(Request("R1", 3100, 0, 7), "E1")
        # Same ID with another body: the ESP answers 400, never a valid Response -> fallback, PC answers.
        decision = allocator.choose(Request("R1", 3100, 0, 8))
        self.assertEqual((decision.source, allocator.mode), ("pc_fallback", "pc_fallback"))
        self.assertIn("HTTP 400", allocator.fallback_reason or "")


class CliEspTest(FakeEspCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = example_config(seed=11)
        self.requests_path = self.tmp / "requests.csv"
        RequestsCsvWriter().write(self.requests_path, requests_for(config))

    def run_cli(self, *extra: str, out: str) -> tuple[int, str, Path]:
        out_path = self.tmp / out / "output.csv"
        argv = ["run", "--config", str(EXAMPLE_CONFIG), "--requests", str(self.requests_path), "--seed", "11",
                "--out", str(out_path), *extra]
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(argv)
        return code, stdout.getvalue() + stderr.getvalue(), out_path

    def test_run_esp_output_identical_to_local_run(self) -> None:
        self.start_fake()
        code, text, esp_out = self.run_cli("--esp", self.address, out="esp")
        self.assertEqual(code, 0, text)
        code, text_local, local_out = self.run_cli(out="local")
        self.assertEqual(code, 0, text_local)
        self.assertEqual(esp_out.read_text(encoding="utf-8"), local_out.read_text(encoding="utf-8"))
        stats = json.loads((esp_out.parent / "metrics.json").read_text(encoding="utf-8"))["allocator_stats"]
        self.assertEqual((stats["mode"], stats["mismatches"]), ("esp", 0))
        self.assertGreater(stats["answers"], 0)
        self.assertIn("0 mismatches", text)

    def test_run_esp_with_log_records_the_esp_choices(self) -> None:
        self.start_fake()
        log = self.tmp / "messages.jsonl"
        code, text, _ = self.run_cli("--esp", self.address, "--log", str(log), out="esp")
        self.assertEqual(code, 0, text)
        lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(lines[0]["type"], "config")
        self.assertTrue(any(line["type"] == "request" for line in lines))

    def test_run_esp_stopped_reports_fallback(self) -> None:
        self.start_fake(stop_after=2)
        code, text, _ = self.run_cli("--esp", self.address, out="esp")
        self.assertEqual(code, 0, text)
        self.assertIn("PC fallback", text)

    def test_bad_esp_address_is_invalid_input(self) -> None:
        code, text, _ = self.run_cli("--esp", "https://x", out="bad")
        self.assertEqual(code, 2)
        self.assertIn("--esp", text)


class GuiEspTest(FakeEspCase):
    """``serve --esp``: the snapshot of design 7.3 carries the ESP indicator and the fallback banner data."""

    def setUp(self) -> None:
        self.start_fake()
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))  # the fallback message
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        address = self.address
        catalog = ScenarioCatalog(
            example_config(), allocator_factory=lambda method: EspAllocator(make_allocator(method), HttpEspLink(address))
        )
        self.session = LiveSession.from_catalog(catalog, "cost", "empty", tmp / "summary.json")
        self.session.start()
        self.addCleanup(self.session.stop)

    def wait_for(self, condition, timeout_s: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            snapshot = self.session.latest_snapshot()
            if condition(snapshot):
                return snapshot
            time.sleep(0.05)
        self.fail(f"condition not reached; last snapshot mode={snapshot['mode']} esp={snapshot['esp']}")

    def test_esp_mode_then_fallback_banner(self) -> None:
        self.assertEqual(self.session.latest_snapshot()["mode"], "esp")
        self.session.submit(0, 7)
        snapshot = self.wait_for(lambda s: s["esp"] is not None and s["esp"]["answers"] >= 1)
        self.assertEqual(snapshot["mode"], "esp")
        self.assertEqual(snapshot["last_decision"]["source"], "esp")
        self.assertIs(snapshot["waiting_for_esp"], False)
        self.fake.shutdown()  # the board disappears
        self.session.submit(0, 12)
        snapshot = self.wait_for(lambda s: s["mode"] == "pc_fallback")
        self.assertIsNotNone(snapshot["fallback_reason"])
        snapshot = self.wait_for(lambda s: s["last_decision"] is not None and s["last_decision"]["request_id"] == "W2")
        self.assertEqual(snapshot["last_decision"]["source"], "pc_fallback")

    def test_restart_retries_the_esp(self) -> None:
        self.session.reset("round_robin", "empty")
        snapshot = self.wait_for(lambda s: s["method"] == "round_robin")
        self.assertEqual(snapshot["mode"], "esp")
        self.assertEqual(HttpEspLink(self.address).get_status()["method"], "round_robin")


if __name__ == "__main__":
    unittest.main()
