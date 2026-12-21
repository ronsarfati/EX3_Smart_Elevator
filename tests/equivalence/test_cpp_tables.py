"""T16: the C++ motion tables equal Python's, value by value (design 2.2, D16).

The tables are the only place where floating point is used, so they are where a compiler or a
library could make the two languages differ (fused multiply-add, sqrt, rounding of to_ms).
"""

from __future__ import annotations

import copy
import itertools
import unittest
from typing import Any

from elevator.core.fleet import FleetModel
from elevator.files.config_validator import ConfigValidator
from tests.equivalence.cpp_support import CppTestCase, example_raw, named_configs

# Speeds and accelerations covering both profiles (triangular k < v²/a and trapezoidal), values at the
# 0.001 resolution limit, and values whose decimal form is not exact in binary.
SPEEDS = (0.001, 0.003, 0.05, 0.3, 0.8, 1.0, 1.2, 1.7, 2.5, 3.7, 7.0, 10.0)
ACCELERATIONS = (0.001, 0.07, 0.3, 0.4, 0.5, 0.65, 1.1, 2.9, 9.0)


def sweep_configs() -> list[dict[str, Any]]:
    """Configurations of up to 16 cars (C9) spanning 200 floors, one car per (speed, acceleration) pair."""
    pairs = list(itertools.product(SPEEDS, ACCELERATIONS))
    configs = []
    for start in range(0, len(pairs), 16):
        raw = example_raw()
        raw["building"]["floors"] = {"min": 0, "max": 200}
        raw["building"]["metadata"]["lobby_floor"] = 0
        base = raw["building"]["elevators"][0]
        cars = []
        for index, (speed, accel) in enumerate(pairs[start : start + 16]):
            car = copy.deepcopy(base)
            car.update(id=f"S{start + index}", floors={"min": 0, "max": 200}, initial_floor=0,
                       max_speed_floors_per_s=speed, acceleration_floors_per_s2=accel)
            cars.append(car)
        raw["building"]["elevators"] = cars
        configs.append(raw)
    return configs


class MotionTablesTest(CppTestCase):
    def cpp_tables(self, raw: dict[str, Any]) -> list[dict]:
        self.cpp({"cmd": "config", "method": "cost", "config": raw})
        return self.cpp({"cmd": "tables"})["cars"]

    @staticmethod
    def python_tables(raw: dict[str, Any]) -> list[dict]:
        return FleetModel(ConfigValidator().build(copy.deepcopy(raw))).tables()

    def test_tables_of_the_test_configurations(self) -> None:
        for name, raw in named_configs().items():
            with self.subTest(config=name):
                self.assertEqual(self.cpp_tables(raw), self.python_tables(raw))

    def test_check_values_of_design_2_2(self) -> None:
        e1, e2 = self.cpp_tables(example_raw())
        self.assertEqual((e1["travel_ms"][7], e1["travel_ms"][12]), (11417, 17667))
        self.assertEqual((e2["travel_ms"][10], e2["travel_ms"][12]), (11333, 13000))

    def test_sweep_of_speeds_and_accelerations_over_200_floors(self) -> None:
        compared = 0
        for raw in sweep_configs():
            cpp, python = self.cpp_tables(raw), self.python_tables(raw)
            for cpp_car, python_car in zip(cpp, python, strict=True):
                with self.subTest(car=python_car["elevator_id"]):
                    self.assertEqual(cpp_car, python_car)
                compared += 1
        self.assertEqual(compared, len(SPEEDS) * len(ACCELERATIONS))


if __name__ == "__main__":
    unittest.main()
