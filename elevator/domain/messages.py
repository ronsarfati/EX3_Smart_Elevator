"""Contract messages (K§8-K§10) as immutable value objects with integer millisecond times (D16).

``from_wire`` assumes validated data (see ``elevator/files/message_validator.py``); ``to_wire``
returns exactly the contract keys, with ``time_s`` in seconds.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from elevator.timeutil import seconds, to_ms

# D8: retry requests are named "<passenger_id>-retry<n>"; input files may not use such IDs.
RETRY_SUFFIX = re.compile(r"-retry\d+$")


@dataclass(frozen=True, slots=True)
class Request:
    """One passenger call (K§9): at ``time_ms`` a passenger at ``src`` asks to go to ``dst``."""

    request_id: str
    time_ms: int
    src: int
    dst: int

    @staticmethod
    def from_wire(data: dict) -> Request:
        return Request(
            request_id=data["request_id"],
            time_ms=to_ms(data["time_s"]),
            src=int(data["src"]),
            dst=int(data["dst"]),
        )

    def to_wire(self) -> dict:
        return {"request_id": self.request_id, "time_s": seconds(self.time_ms), "src": self.src, "dst": self.dst}


@dataclass(frozen=True, slots=True)
class Response:
    """The allocation answer (K§10): exactly two keys on the wire."""

    request_id: str
    elevator_id: str

    @staticmethod
    def from_wire(data: dict) -> Response:
        return Response(request_id=data["request_id"], elevator_id=data["elevator_id"])

    def to_wire(self) -> dict:
        return {"request_id": self.request_id, "elevator_id": self.elevator_id}


@dataclass(frozen=True, slots=True)
class ElevatorState:
    """State report of one car (K§8). ``persons`` and ``load_kg`` are optional sensors."""

    elevator_id: str
    time_ms: int
    floor: int
    queue: tuple[int, ...]
    persons: int | None = None
    load_kg: float | None = None

    @staticmethod
    def from_wire(data: dict) -> ElevatorState:
        persons = data.get("persons")
        load_kg = data.get("load_kg")
        return ElevatorState(
            elevator_id=data["elevator_id"],
            time_ms=to_ms(data["time_s"]),
            floor=int(data["floor"]),
            queue=tuple(int(f) for f in data["queue"]),
            persons=None if persons is None else int(persons),
            load_kg=None if load_kg is None else float(load_kg),
        )

    def to_wire(self) -> dict:
        """Contract object; the optional sensor keys are omitted when unknown (``None``)."""
        wire: dict = {
            "elevator_id": self.elevator_id,
            "time_s": seconds(self.time_ms),
            "floor": self.floor,
            "queue": list(self.queue),
        }
        if self.persons is not None:
            wire["persons"] = self.persons
        if self.load_kg is not None:
            wire["load_kg"] = self.load_kg
        return wire
