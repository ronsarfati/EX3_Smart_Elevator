"""Conversion of the engine's read model into the JSON snapshot of the GUI API (design 7.3).

The functions here are pure (objects in, plain dictionaries out), so they can run in the session
thread and the result can be handed to the HTTP threads without sharing any mutable object.
"""

from __future__ import annotations

from typing import Sequence

from elevator.core.allocators import Decision
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import RETRY_SUFFIX
from elevator.files.output_csv import OutputRow
from elevator.sim.car import CarView
from elevator.sim.engine import EngineSnapshot
from elevator.sim.metrics import MetricsCalculator
from elevator.sim.passenger import Passenger, PassengerState
from elevator.timeutil import seconds


def building_dict(config: BuildingConfig) -> dict:
    return {"name": config.name, "floors": list(config.floors.floors), "lobby": config.lobby_floor}


def car_dict(view: CarView, floors: Sequence[int]) -> dict:
    """One car: position and speed for the animation, sensors (D9) and its passengers."""
    return {
        "id": view.elevator_id,
        "floors": list(floors),
        "position": round(view.position, 3),
        "floor": view.floor,
        "direction": view.direction,
        "speed": round(view.speed, 3),
        "phase": view.phase,
        "doors": view.doors,
        "persons": view.persons,
        "load_kg": view.load_kg,
        "capacity": view.capacity,
        "queue": list(view.queue),
        "riders": [{"id": p.request_id, "dst": p.dst} for p in view.riders],
    }


def waiting_dict(passenger: Passenger) -> dict:
    """A passenger at its floor; ``since_s`` is its first call, the start of its total time (R4, D8)."""
    return {
        "id": passenger.request_id,
        "src": passenger.src,
        "dst": passenger.dst,
        "elevator_id": passenger.elevator_id,
        "since_s": seconds(passenger.first_assign_ms or 0),
        "refused": passenger.state is PassengerState.REFUSED,
    }


def decision_dict(decision: Decision | None) -> dict | None:
    """The last assignment with every car's cost: the key to explain the method (D13)."""
    if decision is None:
        return None
    return {
        "request_id": decision.request_id,
        "elevator_id": decision.elevator_id,
        "source": decision.source,
        "overflow": decision.overflow,
        "cars": [
            {
                "elevator_id": e.elevator_id,
                "eligible": e.eligible,
                "capacity_ok": e.capacity_ok,
                "cost_s": None if e.cost_ms is None else seconds(e.cost_ms),
                # Not in the 7.3 list, shown so that "nearest" can be explained as well as "cost".
                "distance": e.distance,
            }
            for e in decision.evaluations
        ],
    }


def row_dict(row: OutputRow) -> dict:
    return {
        "request_id": row.request_id,
        "time_s": seconds(row.time_ms),
        "src": row.src,
        "dst": row.dst,
        "elevator_id": row.elevator_id,
        "event": row.event,
        "floor": row.floor,
    }


class LiveMetrics:
    """Running means over the passengers delivered so far.

    ``MetricsCalculator`` rejects passengers that are not delivered yet (that is right for a finished
    run), so only the rows of delivered passengers are given to it. The result is cached by number of
    rows because the session publishes about 20 snapshots per second while rows change rarely.
    """

    def __init__(self) -> None:
        self._row_count = -1
        self._value: dict = {}

    def compute(self, rows: Sequence[OutputRow]) -> dict:
        if len(rows) != self._row_count:
            self._row_count = len(rows)
            self._value = self._fresh(rows)
        return self._value

    @staticmethod
    def _fresh(rows: Sequence[OutputRow]) -> dict:
        delivered = {RETRY_SUFFIX.sub("", r.request_id) for r in rows if r.event == "DROPOFF"}
        finished = [r for r in rows if RETRY_SUFFIX.sub("", r.request_id) in delivered]
        metrics = MetricsCalculator.compute(finished)
        retries = len({r.request_id for r in rows if RETRY_SUFFIX.search(r.request_id)})
        return {
            "delivered": metrics.passengers,
            "mean_total_s": round(metrics.mean_total_s, 3),
            "mean_wait_s": round(metrics.mean_wait_s, 3),
            "retries": retries,
        }


def cars_and_waiting(snapshot: EngineSnapshot, config: BuildingConfig) -> tuple[list[dict], list[dict]]:
    """``cars[]`` (in configuration order) and ``waiting[]`` of the snapshot."""
    cars = [car_dict(view, spec.floors.floors) for view, spec in zip(snapshot.cars, config.elevators)]
    waiting = [waiting_dict(p) for p in snapshot.waiting]
    return cars, waiting
