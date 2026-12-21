"""Independent Python/C++ equivalence on NEW random scenarios (tester, T17), plus a sanitizer run.

The coder's grid uses 3 fixed configurations and seeds 101/202/303/7. Here every building is generated
from a fixed RNG seed within the C9 limits (span <= 200, 1..16 cars), with floor lists that have gaps,
random speeds, accelerations (including .xxx5 values that test D16 rounding), door times (including 0),
boarding times and capacities. Each scenario is simulated with ``RecordingAllocator`` and replayed by
``SequenceReplayer`` (tables, every decision, every snapshot compared).

Covers D1, D16, D18, D30, R9, R23, C9, design 6.4 / 7.1.
"""

from __future__ import annotations

import os
import random
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from typing import Any

from elevator.errors import InvalidInputError, SimulationError
from elevator.files.traffic import PROFILE_SHARES, TrafficSettings
from elevator.remote.cpp_process import CXX_FLAGS, CppBuilder, CppCoreProcess
from elevator.remote.replay import CppCoreDriver, PythonCoreDriver, ReplayReport, SequenceReplayer
from tests import REPO_ROOT
from tests.equivalence.cpp_support import CppTestCase, NO_COMPILER_REASON, named_configs, record_run, traffic_files

METHODS = ("cost", "round_robin", "nearest")


def _decimal(rng: random.Random, low: float, high: float) -> float:
    """A decimal with 1 to 4 digits; a quarter of them end in 5 at the 4th decimal (D16 rounding edge)."""
    value = rng.uniform(low, high)
    style = rng.randrange(4)
    if style == 0:
        return round(value, 1)
    if style == 1:
        return round(value, 3)
    if style == 2:
        return round(value, 2)
    return round(round(value, 3) + 0.0005, 4)


def random_config(rng: random.Random, max_span: int = 60, max_cars: int = 16) -> dict[str, Any]:
    """A valid random SimulationConfig with gaps in the floor lists (C9 limits respected)."""
    low = rng.randint(-5, 2)
    span = rng.randint(3, max_span)
    all_floors = list(range(low, low + span + 1))
    if rng.random() < 0.5:
        building_floors: Any = {"min": low, "max": low + span}
        floor_list = all_floors
    else:  # a building list with gaps (never empty, keeps both ends so the span is exact)
        inner = [f for f in all_floors[1:-1] if rng.random() < 0.7]
        floor_list = [all_floors[0], *inner, all_floors[-1]]
        building_floors = rng.sample(floor_list, len(floor_list))  # unsorted on purpose
    lobby = rng.choice(floor_list)
    cars = []
    for index in range(rng.randint(1, max_cars)):
        if index == 0 or rng.random() < 0.3:
            floors = list(floor_list)  # at least one car serves everything (the generator needs trips)
        else:
            floors = sorted({lobby, *rng.sample(floor_list, rng.randint(1, len(floor_list)))})
            if len(floors) < 2:
                floors = sorted({lobby, floor_list[0], floor_list[-1]})
        car_floors: Any = floors
        if floors == floor_list and isinstance(building_floors, dict) and rng.random() < 0.5:
            car_floors = {"min": floors[0], "max": floors[-1]}
        mean = _decimal(rng, 0.3, 3.0)
        cars.append({
            "id": f"K{index}" if rng.random() < 0.8 else f"car-{index}",
            "floors": car_floors,
            "initial_floor": rng.choice(floors),
            "max_weight_kg": rng.choice([75, 150, 160.5, 450, 630, 1000, 1600]),
            "max_persons": rng.randint(1, 20),
            "door_open_s": rng.choice([0, 0.0005, _decimal(rng, 0.5, 3.0)]),
            "door_close_s": rng.choice([0, _decimal(rng, 0.5, 3.0)]),
            "max_speed_floors_per_s": _decimal(rng, 0.2, 5.0),
            "acceleration_floors_per_s2": _decimal(rng, 0.1, 2.5),
            "boarding_time_s": {"mean": mean, "std": _decimal(rng, 0.0, 1.0), "min": round(mean * rng.random(), 3)},
        })
    return {"seed": rng.randint(0, 10**6), "building": {"name": "Random tester building", "floors": building_floors,
                                                         "metadata": {"lobby_floor": lobby}, "elevators": cars}}


class RandomScenarioEquivalenceTest(CppTestCase):
    """Covers D1, D16, D30: zero difference on random buildings the coder never used."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self._tmp.name) / "messages.jsonl"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def replay(self, lines: list[dict]) -> ReplayReport:
        return SequenceReplayer(PythonCoreDriver(), CppCoreDriver(self.process)).replay(lines)

    def _run_scenarios(self, master_seed: int, count: int, max_span: int, hold: bool = False) -> dict[str, int]:
        rng = random.Random(master_seed)
        totals = {"replayed": 0, "decisions": 0, "skipped_sim": 0, "overflow": 0, "cars": 0}
        for number in range(count):
            raw = random_config(rng, max_span=max_span)
            profile = rng.choice(sorted(PROFILE_SHARES))
            traffic = TrafficSettings(profile=profile, duration_s=rng.choice([120.0, 300.0, 600.0]),
                                      num_requests=rng.randint(5, 120))
            method = METHODS[number % 3]
            seed = rng.randint(10_000, 99_999)
            with self.subTest(scenario=number, method=method, profile=profile, seed=seed,
                              cars=len(raw["building"]["elevators"])):
                try:
                    lines, _ = record_run(raw, traffic, method, seed, self.log_path,
                                          hold_door_every_ms=rng.choice([1500, 4000]) if hold else None)
                except SimulationError:
                    totals["skipped_sim"] += 1  # the Python simulator itself gives up (50 refusals)
                    continue
                except InvalidInputError as exc:
                    self.fail(f"generated config is invalid: {exc}\n{raw}")
                report = self.replay(lines)
                self.assertTrue(report.ok, f"{report.first_difference}\nconfig={raw}")
                totals["replayed"] += 1
                totals["decisions"] += report.decisions
                totals["cars"] += len(raw["building"]["elevators"])
                totals["overflow"] += sum(1 for line in lines if line["type"] == "request" and line["decision"]["overflow"])
        return totals

    def test_random_buildings_zero_difference(self) -> None:
        """Covers D1, D16, D30, C9: 90 random buildings x 3 methods, new seeds."""
        totals = self._run_scenarios(master_seed=20261221, count=90, max_span=60)
        self.assertGreaterEqual(totals["replayed"], 70, totals)
        self.assertGreater(totals["decisions"], 3000, totals)
        self.assertGreater(totals["overflow"], 0, totals)

    def test_random_tall_buildings_up_to_the_c9_span(self) -> None:
        """Covers C9 (span up to 200) and long motion tables."""
        totals = self._run_scenarios(master_seed=777001, count=12, max_span=200)
        self.assertGreaterEqual(totals["replayed"], 8, totals)

    def test_random_buildings_with_door_blocked_button(self) -> None:
        """Covers D9/D21 reopenings in random buildings (late states, reopen at a floor)."""
        totals = self._run_scenarios(master_seed=4242, count=15, max_span=40, hold=True)
        self.assertGreaterEqual(totals["replayed"], 10, totals)

    def test_span_200_and_16_cars_limits_are_accepted_and_201_or_17_refused(self) -> None:
        """Covers C9 boundaries on both sides, through the C++ config command and Python."""
        rng = random.Random(5)
        raw = random_config(rng, max_span=3, max_cars=1)
        car = raw["building"]["elevators"][0]
        for span, cars, ok in ((200, 16, True), (201, 1, False), (200, 17, False)):
            with self.subTest(span=span, cars=cars):
                raw["building"]["floors"] = {"min": -100, "max": -100 + span}
                elevators = []
                for i in range(cars):
                    elevators.append(dict(car, id=f"Z{i}", floors={"min": -100, "max": -100 + span},
                                          initial_floor=-100 + (i * 13) % (span + 1)))
                raw["building"]["elevators"] = elevators
                raw["building"]["metadata"] = {"lobby_floor": 0}
                reply = self.process.call({"cmd": "config", "method": "cost", "config": raw})
                self.assertIs(reply["ok"], ok, reply)
                if ok:
                    python = PythonCoreDriver()
                    python.configure("cost", raw)
                    tables = self.cpp({"cmd": "tables"})["cars"]
                    self.assertEqual(len(tables[0]["travel_ms"]), span + 1)
                    self.assertEqual(python.tables(), tables)


class SanitizerRunTest(unittest.TestCase):
    """Covers memory safety of C8/C9: alloc_cli built with -fsanitize=address,undefined replays sequences
    with zero difference and no sanitizer report."""

    @classmethod
    def setUpClass(cls) -> None:
        compiler = CppBuilder(REPO_ROOT).find_compiler()
        if compiler is None:
            raise unittest.SkipTest(NO_COMPILER_REASON)
        cls._tmp = tempfile.TemporaryDirectory()
        cls.binary = Path(cls._tmp.name) / "alloc_cli_asan"
        command = CppBuilder(REPO_ROOT).build_command(compiler, cls.binary)
        flags = [f for f in command if f != "-O2"]
        flags[1:1] = ["-O1", "-g", "-fno-omit-frame-pointer", "-fsanitize=address,undefined",
                      "-fno-sanitize-recover=all"]
        result = subprocess.run(flags, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            cls._tmp.cleanup()
            raise unittest.SkipTest(f"sanitizers not available with {compiler}: {result.stderr[-300:]}")
        assert set(CXX_FLAGS) - {"-O2"} <= set(flags)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_sanitized_replays_and_hostile_inputs(self) -> None:
        """Covers D30 + robustness: replays (3 configs + random) and hostile lines under ASan/UBSan."""
        env = dict(os.environ, ASAN_OPTIONS="abort_on_error=1:detect_leaks=0", UBSAN_OPTIONS="print_stacktrace=1")
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.dict(os.environ, env):
            log_path = Path(tmp) / "m.jsonl"
            process = CppCoreProcess(self.binary)
            process.start()
            try:
                traffic = traffic_files()["lunch_heavy"]
                rng = random.Random(99)
                configs = list(named_configs().items()) + [(f"random{i}", random_config(rng)) for i in range(4)]
                decisions = 0
                for name, raw in configs:
                    for method in METHODS:
                        settings = traffic if name != "tiny_capacity" else traffic_files()["lunch_light"]
                        try:
                            lines, _ = record_run(raw, settings, method, 31337, log_path, hold_door_every_ms=3000)
                        except SimulationError:
                            continue
                        report = SequenceReplayer(PythonCoreDriver(), CppCoreDriver(process)).replay(lines)
                        self.assertTrue(report.ok, f"{name}/{method}: {report.first_difference}")
                        decisions += report.decisions
                self.assertGreater(decisions, 1000)
                for line in ("[" * 5000, '{"a":' * 5000, '{"cmd":"choose","request":{"request_id":"\\ud800","time_s":1e308}}',
                             '{"cmd":"config","method":"cost","config":{"seed":1,"building":{"name":"x","floors":'
                             '{"min":-9223372036854775808,"max":9223372036854775807},"elevators":[]}}}',
                             '{"cmd":"plan","anchor":{"floor":2147483647,"direction":1,"stopped":false},'
                             '"riders":[{"pid":"a","src":-2147483648,"dst":2147483647,"seq":9223372036854775807}],'
                             '"waiting":[]}', '{"cmd":"state","state":{"elevator_id":"E1","time_s":1e9,'
                             '"floor":0,"queue":[-9223372036854775808]}}', "\"" + "\\u0000" * 3000 + "\""):
                    process.call_line(line)  # any answer is fine; a sanitizer abort is not
                process.call({"cmd": "snapshot"})
            finally:
                process.close()


if __name__ == "__main__":
    unittest.main()
