"""Independent tester checks of the ``run`` pipeline (T12): invariants on many seeded runs, contract format of
``output.csv``, determinism across processes, metrics on another group's file, CLI errors.

Covers R17, R18, R21, R48, R54, R60-R63, K§12, D8, D12, D17, D20, D23, D24, D25, design 2.14, 11.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

from elevator.domain.config import BuildingConfig
from elevator.domain.messages import RETRY_SUFFIX, Request
from elevator.errors import InvalidInputError
from elevator.files.output_csv import OUTPUT_HEADER, OutputCsvReader, OutputCsvWriter
from elevator.sim.metrics import MetricsCalculator
from tests import EXAMPLE_CONFIG, REPO_ROOT
from tests.sim_fixtures import TINY_CONFIG, example_config, generated_requests, simulate, tiny_config

METHODS = ("cost", "round_robin", "nearest")
PROFILES = ("up_peak", "down_peak", "lunch", "interfloor")
LOADS = {"light": 40, "heavy": 150}  # C8: requests per 600 s
SEEDS = (11, 12)


class ManyRunsInvariantsTest(unittest.TestCase):
    """Invariants (testing strategy layer 3) on 3 methods x 4 profiles x 2 loads x 2 seeds x configs."""

    def _check(self, config: BuildingConfig, requests: list[Request], method: str, label: str) -> None:
        result, spy = simulate(config, requests, method)
        rows = list(result.rows)
        capacity = {spec.id: spec.capacity for spec in config.elevators}
        trips = {r.request_id: (r.src, r.dst, r.time_ms) for r in requests}
        # rows sorted by time (D24)
        times = [r.time_ms for r in rows]
        self.assertEqual(times, sorted(times), label)
        assign_car: dict[str, str] = {}
        first_assign: dict[str, int] = {}
        pickup: dict[str, int] = {}
        dropoff: dict[str, int] = {}
        inside: dict[str, int] = defaultdict(int)
        for row in rows:
            base = RETRY_SUFFIX.sub("", row.request_id)
            src, dst, t_call = trips[base]
            self.assertEqual((row.src, row.dst), (src, dst), label)
            self.assertEqual(row.floor, dst if row.event == "DROPOFF" else src, (label, row))  # R62
            self.assertTrue(config.elevator(row.elevator_id).serves(src, dst), (label, row))  # R71
            if row.event == "ASSIGN":
                self.assertNotIn(row.request_id, assign_car, (label, "two ASSIGN rows", row))
                assign_car[row.request_id] = row.elevator_id
                first_assign.setdefault(base, row.time_ms)
            else:
                self.assertEqual(row.elevator_id, assign_car[row.request_id], (label, row))  # same car as ASSIGN
                if row.event == "PICKUP":
                    pickup[base] = row.time_ms
                    inside[row.elevator_id] += 1
                    self.assertLessEqual(inside[row.elevator_id], capacity[row.elevator_id], (label, row))
                else:
                    self.assertNotIn(base, dropoff, label)
                    dropoff[base] = row.time_ms
                    inside[row.elevator_id] -= 1
        for pid, (_, _, t_call) in trips.items():
            self.assertIn(pid, dropoff, (label, pid, "never delivered"))
            self.assertEqual(first_assign[pid], t_call, label)
            self.assertGreaterEqual(pickup[pid] - first_assign[pid], 0, (label, pid))
            self.assertGreater(dropoff[pid] - pickup[pid], 0, (label, pid))
        for state in spy.states:
            self.assertLessEqual(state.persons, capacity[state.elevator_id], label)
            self.assertEqual(state.load_kg, 75.0 * state.persons, label)  # D18
        self.assertEqual(result.metrics.passengers, len(requests), label)

    def test_example_building_all_cells(self) -> None:
        for std_zero in (False, True):
            for profile in PROFILES:
                for load, n in LOADS.items():
                    for seed in SEEDS:
                        config = example_config(std_zero).with_seed(seed)
                        requests = generated_requests(config, profile, n, 600.0)
                        for method in METHODS:
                            with self.subTest(std_zero=std_zero, profile=profile, load=load, seed=seed, method=method):
                                self._check(config, requests, method, f"ex {profile} {load} {seed} {method}")

    def test_tiny_building_light_load(self) -> None:
        for profile in PROFILES:
            for seed in SEEDS + (1, 2, 3):
                config = tiny_config().with_seed(seed)
                requests = generated_requests(config, profile, LOADS["light"], 600.0)
                for method in METHODS:
                    with self.subTest(profile=profile, seed=seed, method=method):
                        self._check(config, requests, method, f"tiny {profile} {seed} {method}")

    def test_tiny_building_heavy_load_completes_and_reports_refusals(self) -> None:
        """Design 2.11, D8 refinement: 150 requests in 600 s on two capacity-1 cars saturate the building; a
        passenger is refused more than 50 times, yet the run goes on until everyone is delivered and the
        refusals are reported in the metrics."""
        config = tiny_config().with_seed(1)
        requests = generated_requests(config, "down_peak", 150, 600.0)
        result, _ = simulate(config, requests, "cost")
        m = result.metrics
        self.assertEqual(m.passengers, 150)
        self.assertGreater(m.max_retries_per_passenger, 50)
        self.assertGreaterEqual(m.retries, m.max_retries_per_passenger)
        self.assertLessEqual(m.passengers_with_retries, 150)


class OutputFormatTest(unittest.TestCase):
    """K§12, D24: header, 3 decimals, round trip through the reader, 3 rows per delivered ID."""

    def test_round_trip_and_format(self) -> None:
        config = tiny_config().with_seed(3)
        requests = generated_requests(config, "lunch", 40, 300.0)
        result, _ = simulate(config, requests, "round_robin")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "output.csv"
            OutputCsvWriter().write(path, result.rows)
            raw = path.read_bytes()
            lines = raw.decode("utf-8").split("\n")
            self.assertEqual(lines[0], ",".join(OUTPUT_HEADER))
            self.assertEqual(lines[-1], "")  # final newline, no CR
            self.assertNotIn(b"\r", raw)
            for line in lines[1:-1]:
                cells = line.split(",")
                self.assertEqual(len(cells), 7, line)
                self.assertRegex(cells[1], r"^[0-9]+\.[0-9]{3}$")
                self.assertIn(cells[5], ("ASSIGN", "PICKUP", "DROPOFF"))
            back = OutputCsvReader().read(path)
            self.assertEqual(back, list(result.rows))
            self.assertEqual(MetricsCalculator.compute(back), result.metrics)
        events: dict[str, list[str]] = defaultdict(list)
        for row in result.rows:
            events[row.request_id].append(row.event)
        for rid, seen in events.items():
            self.assertIn(seen, (["ASSIGN"], ["ASSIGN", "PICKUP", "DROPOFF"]), rid)


class OtherGroupFileTest(unittest.TestCase):
    """Design 2.14: metrics from a contract file written by "another group" (2-decimal or integer times, rows
    grouped by request, other car names, negative floor, a retry).
    Totals: R1 22.22 - 3.10 = 19.12; R2 20 - 4 = 16 (from the first ASSIGN); R3 30.75 - 6 = 24.75.
    Waits 2.0, 8.5, 1.25; rides 17.12, 7.5, 23.5; p95 = max = 24.75; 6 distinct stops; 1 retry ID."""

    CONTENT = (
        "request_id,time_s,src,dst,elevator_id,event,floor\r\n"
        "R1,3.10,0,7,E1,ASSIGN,0\r\n"
        "R1,5.10,0,7,E1,PICKUP,0\r\n"
        "R1,22.22,0,7,E1,DROPOFF,7\r\n"
        "R2,4,2,0,Lift-B,ASSIGN,2\r\n"
        "R2-retry1,10.5,2,0,Lift-A,ASSIGN,2\r\n"
        "R2-retry1,12.5,2,0,Lift-A,PICKUP,2\r\n"
        "R2-retry1,20,2,0,Lift-A,DROPOFF,0\r\n"
        "R3,6.0,-1,3,Lift-A,ASSIGN,-1\r\n"
        "R3,7.25,-1,3,Lift-A,PICKUP,-1\r\n"
        "R3,30.75,-1,3,Lift-A,DROPOFF,3\r\n"
    )

    def _write(self, text: str) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "output.csv"
        path.write_bytes(text.encode("utf-8"))
        return path

    def test_metrics(self) -> None:
        rows = OutputCsvReader().read(self._write(self.CONTENT))
        self.assertEqual(len(rows), 10)
        m = MetricsCalculator.compute(rows)
        self.assertEqual(m.passengers, 3)
        self.assertAlmostEqual(m.mean_total_s, (19.12 + 16 + 24.75) / 3)
        self.assertAlmostEqual(m.mean_wait_s, (2.0 + 8.5 + 1.25) / 3)
        self.assertAlmostEqual(m.mean_ride_s, (17.12 + 7.5 + 23.5) / 3)
        self.assertAlmostEqual(m.p95_total_s, 24.75)
        self.assertAlmostEqual(m.max_total_s, 24.75)
        self.assertEqual(m.stops, 6)
        self.assertEqual(m.retries, 1)

    def test_bad_rows_listed_together(self) -> None:
        bad = "request_id,time_s,src,dst,elevator_id,event,floor\nR1,3.1,0,7,E1,BOARD,0\nR1,-1,0,7,E1,ASSIGN,0\nR1,1,0,7\n"
        with self.assertRaises(InvalidInputError) as ctx:
            OutputCsvReader().read(self._write(bad))
        self.assertGreaterEqual(len(ctx.exception.lines()), 3, ctx.exception.lines())

    def test_wrong_header(self) -> None:
        with self.assertRaises(InvalidInputError):
            OutputCsvReader().read(self._write("request_id,time_s,src,dst\nR1,3.1,0,7\n"))

    def test_missing_pickup_is_rejected_by_metrics(self) -> None:
        text = "request_id,time_s,src,dst,elevator_id,event,floor\nR1,3.1,0,7,E1,ASSIGN,0\nR1,22,0,7,E1,DROPOFF,7\n"
        with self.assertRaises(InvalidInputError):
            MetricsCalculator.compute(OutputCsvReader().read(self._write(text)))


def run_cli(*args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", "elevator", *args], cwd=REPO_ROOT, capture_output=True, text=True, env=env, timeout=120)


class CliProcessTest(unittest.TestCase):
    """D23/D20 determinism across processes (different hash seeds); D25 / design 11 exit codes."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _generate(self, config: Path, name: str = "requests.csv") -> Path:
        out = self.tmp / name
        traffic = self.tmp / "traffic.json"
        traffic.write_text(json.dumps({"profile": "lunch", "duration_s": 600, "num_requests": 60}), encoding="utf-8")
        proc = run_cli("generate", "--config", str(config), "--traffic", str(traffic), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return out

    def test_same_seed_byte_identical_output_in_two_processes(self) -> None:
        for config in (EXAMPLE_CONFIG, TINY_CONFIG):
            requests = self._generate(config)
            outputs = []
            for i, hash_seed in enumerate(("1", "987")):
                out = self.tmp / f"out{i}" / "output.csv"
                proc = run_cli("run", "--config", str(config), "--requests", str(requests), "--method", "cost",
                               "--out", str(out), env_extra={"PYTHONHASHSEED": hash_seed})
                self.assertEqual(proc.returncode, 0, proc.stderr)
                outputs.append(out.read_bytes())
                self.assertTrue((out.parent / "metrics.json").exists())
            self.assertEqual(outputs[0], outputs[1], config.name)

    def test_seed_option_changes_boarding_but_not_requests(self) -> None:
        requests = self._generate(EXAMPLE_CONFIG)
        outs = []
        for seed in ("5", "6"):
            out = self.tmp / f"s{seed}" / "output.csv"
            proc = run_cli("run", "--config", str(EXAMPLE_CONFIG), "--requests", str(requests), "--seed", seed, "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            outs.append(out.read_text(encoding="utf-8"))
            self.assertEqual(json.loads((out.parent / "metrics.json").read_text())["seed"], int(seed))
        self.assertNotEqual(outs[0], outs[1])

    def _assert_input_error(self, proc: subprocess.CompletedProcess) -> None:
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertTrue(proc.stderr.strip(), "an explanation must be printed")

    def test_missing_config_file(self) -> None:
        requests = self._generate(EXAMPLE_CONFIG)
        out = self.tmp / "x" / "output.csv"
        self._assert_input_error(run_cli("run", "--config", str(self.tmp / "nope.json"), "--requests", str(requests), "--out", str(out)))
        self.assertFalse(out.exists())

    def test_missing_requests_file(self) -> None:
        self._assert_input_error(run_cli("run", "--config", str(EXAMPLE_CONFIG), "--requests", str(self.tmp / "nope.csv"),
                                         "--out", str(self.tmp / "o.csv")))

    def test_invalid_config_extra_key_and_bad_json(self) -> None:
        requests = self._generate(EXAMPLE_CONFIG)
        raw = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
        raw["building"]["elevators"][0]["colour"] = "red"
        raw["building"]["elevators"][1]["max_persons"] = 0
        bad = self.tmp / "bad.json"
        bad.write_text(json.dumps(raw), encoding="utf-8")
        proc = run_cli("run", "--config", str(bad), "--requests", str(requests), "--out", str(self.tmp / "o.csv"))
        self._assert_input_error(proc)
        self.assertGreaterEqual(len(proc.stderr.strip().splitlines()), 2, proc.stderr)  # every issue listed
        broken = self.tmp / "broken.json"
        broken.write_text("{\"seed\": 1,", encoding="utf-8")
        self._assert_input_error(run_cli("run", "--config", str(broken), "--requests", str(requests), "--out", str(self.tmp / "o.csv")))

    def test_config_is_a_directory(self) -> None:
        requests = self._generate(EXAMPLE_CONFIG)
        self._assert_input_error(run_cli("run", "--config", str(self.tmp), "--requests", str(requests), "--out", str(self.tmp / "o.csv")))

    def test_unknown_method(self) -> None:
        requests = self._generate(EXAMPLE_CONFIG)
        self._assert_input_error(run_cli("run", "--config", str(EXAMPLE_CONFIG), "--requests", str(requests), "--method", "magic"))

    def test_requests_unservable_for_this_config(self) -> None:
        """A requests file valid for the example but with floor 7 is unservable on the tiny building (0..5)."""
        req = self.tmp / "r.csv"
        req.write_text("request_id,time_s,src,dst\nR1,1.0,0,7\n", encoding="utf-8")
        self._assert_input_error(run_cli("run", "--config", str(TINY_CONFIG), "--requests", str(req), "--out", str(self.tmp / "o.csv")))


if __name__ == "__main__":
    unittest.main()
