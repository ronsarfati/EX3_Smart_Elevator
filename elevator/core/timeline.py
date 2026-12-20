"""Estimated times of a plan: when the doors open at each stop (design 2.6, annexes B and C).

Arrival of a passenger = doors fully open at their ``dst`` (the ``DROPOFF`` time, K§12); pickup =
doors fully open at their ``src``. Every entry and exit takes the car's **mean** boarding time (D20).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from elevator.core.phase import ModelPhase
from elevator.core.planner import Plan

if TYPE_CHECKING:  # only for type hints: car_model imports this module
    from elevator.core.car_model import CarModel


@dataclass(frozen=True, slots=True)
class Timeline:
    """Result of an estimate. The dictionaries map passenger IDs to times in ms, in plan order."""

    dropoff_ms: dict[str, int] = field(default_factory=dict)
    pickup_ms: dict[str, int] = field(default_factory=dict)
    stop_open_ms: tuple[int, ...] = ()
    capacity_ok: bool = True


class TimelineEstimator:
    """Rules of design 2.6, reading the car model's read-only properties."""

    @staticmethod
    def estimate(car: CarModel, plan: Plan, now_ms: int) -> Timeline:
        """Doors-open time of every stop of ``plan`` for ``car`` as believed at ``now_ms``."""
        spec = car.spec
        table = car.table
        board_ms = spec.boarding.mean_ms
        load = len(car.riders)
        capacity_ok = load <= spec.capacity
        if plan.is_empty():
            return Timeline(capacity_ok=capacity_ok)

        first_floor = plan.stops[0].floor
        # The start gives either the doors-open time of the first stop (first_open) or a departure
        # time (departure) from floor ``position``; exactly one of the two is set.
        first_open: int | None = None
        departure = 0
        position = car.floor
        if car.phase is ModelPhase.IDLE:
            if first_floor == car.floor:
                first_open = now_ms + spec.door_open_ms
            else:
                departure = now_ms
        elif car.phase is ModelPhase.OPENING:
            if first_floor == car.floor:
                first_open = max(car.t_open_ms, now_ms)
            else:
                departure = max(car.t_open_ms + spec.door_close_ms, now_ms)
        elif car.phase is ModelPhase.AT_FLOOR:
            if first_floor == car.floor:
                # Doors assumed closing at the end of the exchange, then reopening (D21).
                first_open = max(now_ms, car.exchange_end_ms) + spec.door_open_ms
            else:
                # Annex B: never assume a departure that should already have been reported.
                departure = max(car.exchange_end_ms + spec.door_close_ms, now_ms)
        else:  # MOVING from car.floor toward car.target, left at t0_ms
            first_open = max(car.t0_ms + table.travel_ms(abs(first_floor - car.floor)) + spec.door_open_ms, now_ms)

        dropoff: dict[str, int] = {}
        pickup: dict[str, int] = {}
        stop_open: list[int] = []
        for index, stop in enumerate(plan.stops):
            if index == 0 and first_open is not None:
                doors_open = first_open
            else:
                doors_open = departure + table.travel_ms(abs(stop.floor - position)) + spec.door_open_ms
            for pid in stop.exits:
                dropoff[pid] = doors_open
            for pid in stop.boards:
                pickup[pid] = doors_open
            stop_open.append(doors_open)
            load += len(stop.boards) - len(stop.exits)
            if load > spec.capacity:
                capacity_ok = False
            departure = doors_open + (len(stop.exits) + len(stop.boards)) * board_ms + spec.door_close_ms
            position = stop.floor
        return Timeline(dropoff_ms=dropoff, pickup_ms=pickup, stop_open_ms=tuple(stop_open), capacity_ok=capacity_ok)
