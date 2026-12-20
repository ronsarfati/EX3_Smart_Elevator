"""Shared helpers for the allocation core tests (T7-T9). Not a test module (no ``test_`` prefix)."""

from __future__ import annotations

import copy
import json
from typing import Any

from elevator.core.car_model import CarModel
from elevator.core.motion import MotionTable
from elevator.domain.config import BuildingConfig, ElevatorSpec
from elevator.domain.messages import ElevatorState, Request
from tests import EXAMPLE_CONFIG


def example_raw() -> dict[str, Any]:
    """A fresh copy of the contract example as JSON data."""
    return json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))


def example_config() -> BuildingConfig:
    return BuildingConfig.from_wire(example_raw())


def config_with(elevators: list[dict[str, Any]]) -> BuildingConfig:
    """Example building with another elevator list (each dict overrides keys of the example's E1)."""
    raw = example_raw()
    base = raw["building"]["elevators"][0]
    raw["building"]["elevators"] = [{**copy.deepcopy(base), **changes} for changes in elevators]
    return BuildingConfig.from_wire(raw)


def make_car(spec: ElevatorSpec) -> CarModel:
    return CarModel(spec, MotionTable(spec.speed_milli, spec.accel_milli, spec.floors.span()))


def request(request_id: str, time_ms: int, src: int, dst: int) -> Request:
    return Request(request_id=request_id, time_ms=time_ms, src=src, dst=dst)


def state(elevator_id: str, time_ms: int, floor: int, queue: tuple[int, ...], persons: int | None = None) -> ElevatorState:
    load = None if persons is None else 75.0 * persons
    return ElevatorState(elevator_id=elevator_id, time_ms=time_ms, floor=floor, queue=queue, persons=persons, load_kg=load)


# Golden scenario of design 2.15 (example configuration, mean boarding times).
R1 = request("R1", 3100, 0, 7)
R2 = request("R2", 9850, 0, 12)
# State reports the simulator sends for R1 on E1 (annex B): doors open at 0, departure, doors open at 7, idle.
R1_DOORS_OPEN_AT_0 = state("E1", 5100, 0, (0, 7), persons=1)
R1_DEPARTURE = state("E1", 8800, 0, (7,), persons=1)
R1_DOORS_OPEN_AT_7 = state("E1", 22217, 7, (7,), persons=0)
R1_IDLE_AT_7 = state("E1", 25917, 7, ())
