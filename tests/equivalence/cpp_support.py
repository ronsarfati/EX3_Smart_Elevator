"""Shared helpers of the equivalence tests. Not a test module (no ``test_`` prefix).

``CppTestCase`` builds ``build/alloc_cli`` once per test run and gives each test class one running
process; without a compiler every such class is skipped with the reason below (D29).
"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path
from typing import Any

from elevator.core.allocators import make_allocator
from elevator.core.recording import RecordingAllocator
from elevator.files.config_validator import ConfigValidator
from elevator.files.message_log import MessageLog
from elevator.files.traffic import TrafficSettings
from elevator.gen.generator import RequestGenerator
from elevator.remote.cpp_process import CppBuilder, CppCoreProcess
from elevator.sim.engine import SimulationEngine
from tests import EXAMPLE_CONFIG, REPO_ROOT

TINY_CONFIG = REPO_ROOT / "configs" / "tiny_capacity.config.json"
TRAFFIC_DIR = REPO_ROOT / "configs" / "traffic"
NO_COMPILER_REASON = "no C++ compiler found ($CXX, clang++, c++, g++): Python/C++ equivalence tests skipped (D29)"

_binary: Path | None = None


def alloc_cli_binary() -> Path:
    """Path of an up-to-date ``alloc_cli`` (built at most once per run); ``SkipTest`` without a compiler."""
    global _binary
    if _binary is None:
        builder = CppBuilder(REPO_ROOT)
        if builder.find_compiler() is None:
            raise unittest.SkipTest(NO_COMPILER_REASON)
        _binary = builder.ensure_built()  # a build failure is a real error: CppCoreError, not a skip
    return _binary


class CppTestCase(unittest.TestCase):
    """Test class owning one ``alloc_cli`` process (``self.process``) for all its tests."""

    process: CppCoreProcess

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.process = CppCoreProcess(alloc_cli_binary())
        cls.process.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.process.close()
        super().tearDownClass()

    def cpp(self, command: dict[str, Any]) -> dict[str, Any]:
        """One command that must succeed; returns the reply."""
        reply = self.process.call(command)
        self.assertIs(reply.get("ok"), True, f"alloc_cli refused {command.get('cmd')}: {reply}")
        return reply


def load_raw(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def example_raw() -> dict[str, Any]:
    return load_raw(EXAMPLE_CONFIG)


def tiny_raw() -> dict[str, Any]:
    return load_raw(TINY_CONFIG)


def _car(car_id: str, floors: Any, initial: int, speed: float, accel: float, door_open: float, door_close: float,
         mean: float, max_persons: int = 10, max_weight_kg: float = 900) -> dict[str, Any]:
    return {
        "id": car_id,
        "floors": floors,
        "initial_floor": initial,
        "max_weight_kg": max_weight_kg,
        "max_persons": max_persons,
        "door_open_s": door_open,
        "door_close_s": door_close,
        "max_speed_floors_per_s": speed,
        "acceleration_floors_per_s2": accel,
        "boarding_time_s": {"mean": mean, "std": 0.3, "min": 0.2},
    }


def skip_floors_raw() -> dict[str, Any]:
    """Three cars with skipped floors and different motion profiles (the anchor must skip unserved floors).

    Built in memory (design T17 asks for a skip-floor configuration; none is stored in ``configs/``).
    """
    return {
        "seed": 5,
        "building": {
            "name": "Skip floor test building",
            "floors": {"min": -1, "max": 15},
            "metadata": {"lobby_floor": 0},
            "elevators": [
                _car("L", {"min": -1, "max": 15}, 0, 1.0, 0.6, 1.5, 2.0, 0.9, max_persons=8, max_weight_kg=700),
                _car("X", [-1, 0, 8, 9, 10, 15], 15, 2.5, 1.1, 1.2, 1.6, 0.7),
                _car("O", [-1, 1, 3, 5, 7, 9, 11, 13, 15], 1, 1.6, 0.75, 1.0, 1.3, 1.1, max_persons=4),
            ],
        },
    }


def named_configs() -> dict[str, dict[str, Any]]:
    """The configurations used by the equivalence tests, by name."""
    return {"example": example_raw(), "tiny_capacity": tiny_raw(), "skip_floors": skip_floors_raw()}


def traffic_files() -> dict[str, TrafficSettings]:
    """The 8 experiment traffic files of ``configs/traffic`` (4 profiles x light/heavy), by file stem."""
    settings: dict[str, TrafficSettings] = {}
    for path in sorted(TRAFFIC_DIR.glob("*.json")):
        data = load_raw(path)
        settings[path.stem] = TrafficSettings(
            profile=data["profile"], duration_s=float(data["duration_s"]), num_requests=int(data["num_requests"])
        )
    return settings


def record_run(raw_config: dict[str, Any], traffic: TrafficSettings, method: str, seed: int, log_path: Path,
               hold_door_every_ms: int | None = None) -> tuple[list[dict], int]:
    """Simulate one run with a ``RecordingAllocator`` and return (message log lines, successful door holds).

    With ``hold_door_every_ms`` the run is advanced step by step and the "door blocked" button (D9) is
    pressed on every car at each step, which adds reopenings and late state messages to the sequence.
    """
    config = ConfigValidator().build(copy.deepcopy(raw_config)).with_seed(seed)
    requests = RequestGenerator(config, traffic).generate()
    holds = 0
    with MessageLog.open_for_write(log_path) as log:
        engine = SimulationEngine(config, RecordingAllocator(make_allocator(method), log, method))
        engine.load_requests(requests)
        if hold_door_every_ms is not None:
            end_ms = int(traffic.duration_s * 1000)
            for time_ms in range(0, end_ms + 1, hold_door_every_ms):
                engine.run_until(time_ms)
                for spec in config.elevators:
                    if "held" in engine.hold_door(spec.id):
                        holds += 1
        engine.run_to_completion()
    return MessageLog.read(log_path), holds
