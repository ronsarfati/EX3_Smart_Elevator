"""All car models of a building, the global assignment counter and the routing of state reports."""

from __future__ import annotations

from typing import Sequence

from elevator.core.car_model import CarEvaluation, CarModel
from elevator.core.motion import MotionTable
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import ElevatorState, Request
from elevator.errors import NoEligibleCarError, UnknownElevatorError


class FleetModel:
    """One ``CarModel`` per elevator, in configuration order (the tie-breaker everywhere, D16, D22)."""

    def __init__(self, config: BuildingConfig) -> None:
        self._config = config
        self._cars = tuple(
            CarModel(spec, MotionTable(spec.speed_milli, spec.accel_milli, spec.floors.span()))
            for spec in config.elevators
        )
        # Global assignment order of passengers, shared by all cars (``seq`` of the planner).
        self._next_seq = 0

    @property
    def config(self) -> BuildingConfig:
        return self._config

    @property
    def cars(self) -> tuple[CarModel, ...]:
        return self._cars

    def car(self, elevator_id: str) -> CarModel:
        """The model of one car; ``UnknownElevatorError`` for an unknown ID."""
        return self._cars[self._config.index_of(elevator_id)]

    def evaluate(self, request: Request) -> tuple[CarEvaluation, ...]:
        """One evaluation per car, in configuration order (design 2.7). Changes nothing."""
        return tuple(car.evaluate(request, self._next_seq) for car in self._cars)

    def candidates(self, evaluations: Sequence[CarEvaluation]) -> tuple[tuple[CarEvaluation, ...], bool]:
        """Capacity filter of D17: eligible cars whose plan never exceeds capacity; if there is none,
        every eligible car with ``overflow = True``. Raises ``NoEligibleCarError`` if no car serves the trip."""
        eligible = tuple(e for e in evaluations if e.eligible)
        if not eligible:
            raise NoEligibleCarError("no elevator serves both floors of this request")
        with_room = tuple(e for e in eligible if e.capacity_ok)
        if with_room:
            return with_room, False
        return eligible, True

    def assign(self, request: Request, elevator_id: str) -> None:
        """Commit ``request`` to a car (final, R56). The car must serve both floors (R71)."""
        car = self.car(elevator_id)
        if not car.spec.serves(request.src, request.dst):
            raise UnknownElevatorError(
                f"elevator '{elevator_id}' does not serve floors {request.src} and {request.dst} (request {request.request_id})"
            )
        car.assign(request, self._next_seq)
        self._next_seq += 1

    def apply_state(self, state: ElevatorState) -> None:
        """Route a state report to its car (``UnknownElevatorError`` for an unknown ID)."""
        self.car(state.elevator_id).apply_state(state)

    def snapshot(self) -> list[dict]:
        """Every car's snapshot (design 7.1), compared with the C++ core."""
        return [car.snapshot() for car in self._cars]

    def tables(self) -> list[dict]:
        """Every car's motion tables (design 7.1), compared with the C++ core."""
        return [{"elevator_id": car.elevator_id, **car.table.to_wire()} for car in self._cars]

    def stats(self) -> dict:
        """Mismatch counters summed over the cars (D15)."""
        return {
            "queue_mismatches": sum(car.queue_mismatches for car in self._cars),
            "persons_mismatches": sum(car.persons_mismatches for car in self._cars),
        }
