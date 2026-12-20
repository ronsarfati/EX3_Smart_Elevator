"""Validation of the contract messages ``Request``, ``Response`` and ``ElevatorState`` (K§8-K§10).

Besides the schema rules it applies K§13.6 (a request is a real, servable trip) and K§13.8 (the car
in a response serves both floors). Used by the CSV reader, the GUI form and the ESP client (D25).
"""

from __future__ import annotations

from elevator.domain.config import BuildingConfig, ElevatorSpec
from elevator.domain.messages import Request
from elevator.errors import UnknownElevatorError, ValidationIssue
from elevator.files.strict_json import JsonChecker


def _find_elevator(config: BuildingConfig, elevator_id: str) -> ElevatorSpec | None:
    try:
        return config.elevator(elevator_id)
    except UnknownElevatorError:
        return None


class MessageValidator:
    """Each method returns the list of issues (empty = valid); none of them raises."""

    def trip(self, src: int, dst: int, config: BuildingConfig, path: str = "") -> list[ValidationIssue]:
        """K§13.6: ``src != dst`` and at least one car stops at both floors."""
        if src == dst:
            return [ValidationIssue(path or "src", f"src and dst are both {src} (K§13.6)")]
        if not config.servable(src, dst):
            return [ValidationIssue(path or "dst", f"no elevator serves both floor {src} and floor {dst} (K§13.6)")]
        return []

    def request(self, data: object, config: BuildingConfig) -> list[ValidationIssue]:
        checker = JsonChecker()
        message = checker.object(data, "", required=("request_id", "time_s", "src", "dst"))
        if message is None:
            return checker.issues
        checker.string(message, "request_id", "", min_length=1)
        checker.number(message, "time_s", "", minimum=0)
        src = checker.integer(message, "src", "")
        dst = checker.integer(message, "dst", "")
        if src is not None and dst is not None:
            checker.issues.extend(self.trip(src, dst, config))
        return checker.issues

    def response(self, data: object, request: Request, config: BuildingConfig) -> list[ValidationIssue]:
        """A valid ``Response`` *for this request*: same ID, known car serving src and dst (K§13.8)."""
        checker = JsonChecker()
        message = checker.object(data, "", required=("request_id", "elevator_id"))
        if message is None:
            return checker.issues
        request_id = checker.string(message, "request_id", "")
        if request_id is not None and request_id != request.request_id:
            checker.add("request_id", f"answers '{request_id}' instead of '{request.request_id}'")
        elevator_id = checker.string(message, "elevator_id", "")
        if elevator_id is None:
            return checker.issues
        spec = _find_elevator(config, elevator_id)
        if spec is None:
            checker.add("elevator_id", f"unknown elevator '{elevator_id}'")
        elif not spec.serves(request.src, request.dst):
            checker.add(
                "elevator_id",
                f"elevator '{elevator_id}' does not serve both floor {request.src} and floor {request.dst} (K§13.8)",
            )
        return checker.issues

    def state(self, data: object, config: BuildingConfig) -> list[ValidationIssue]:
        """Schema rules, plus: known car, ``floor`` is a building floor, queued floors are car floors."""
        checker = JsonChecker()
        message = checker.object(
            data, "", required=("elevator_id", "time_s", "floor", "queue"), optional=("persons", "load_kg")
        )
        if message is None:
            return checker.issues
        elevator_id = checker.string(message, "elevator_id", "")
        spec = None if elevator_id is None else _find_elevator(config, elevator_id)
        if elevator_id is not None and spec is None:
            checker.add("elevator_id", f"unknown elevator '{elevator_id}'")
        checker.number(message, "time_s", "", minimum=0)
        floor = checker.integer(message, "floor", "")
        if floor is not None and not config.floors.contains(floor):
            checker.add("floor", f"floor {floor} is not a building floor")
        queue = checker.integer_list(message, "queue", "")
        if queue is not None and spec is not None:
            for i, stop in enumerate(queue):
                if not spec.serves_floor(stop):
                    checker.add(f"queue[{i}]", f"elevator '{spec.id}' does not stop at floor {stop}")
        checker.integer(message, "persons", "", minimum=0)
        checker.number(message, "load_kg", "", minimum=0)
        return checker.issues
