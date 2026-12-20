"""Effects returned by ``SimCar`` (design 4.3, section 8 "effects as return values").

A car never touches the event queue, the output rows or the allocator itself: it returns these
small objects and the engine applies them in emission order. This keeps ``SimCar`` testable alone
and puts every side effect in one place (D23).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from elevator.domain.messages import ElevatorState
from elevator.sim.events import EventKind
from elevator.sim.passenger import Passenger


@dataclass(frozen=True, slots=True)
class ScheduleEvent:
    """Ask the engine to queue a car event of this car at ``time_ms`` (``epoch`` invalidates older ones)."""

    kind: EventKind
    time_ms: int
    epoch: int


@dataclass(frozen=True, slots=True)
class StateReport:
    """A state message for the allocator (annex B, D15)."""

    state: ElevatorState


@dataclass(frozen=True, slots=True)
class PassengerEvent:
    """``PICKUP`` or ``DROPOFF`` of one passenger: becomes an ``output.csv`` row."""

    event: str
    passenger: Passenger
    time_ms: int
    floor: int


@dataclass(frozen=True, slots=True)
class RetryNeeded:
    """A refused passenger must call again at ``time_ms`` (the departure of the full car, D8)."""

    passenger: Passenger
    time_ms: int


Effect = Union[ScheduleEvent, StateReport, PassengerEvent, RetryNeeded]
