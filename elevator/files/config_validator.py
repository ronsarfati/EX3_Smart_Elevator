"""Validation of the simulation configuration (contract schema + K§13 + D16 + D18 + C9).

The contract's JSON Schema is checked by hand (D26: no third-party library), then the rules the
schema cannot express (K§13.1-5 and 7), the rounding limit of D16, the capacity rule of D18 and the
implementation limits of design C9. Every issue is collected with its JSON path (D25).
"""

from __future__ import annotations

import json
from pathlib import Path

from elevator.domain.config import BuildingConfig, FloorSet, effective_capacity
from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.strict_json import JsonChecker, is_integer, join_path, loads_strict
from elevator.timeutil import to_ms

# Design C9: limits that keep the motion tables and the fleet small enough for the ESP32.
MAX_FLOOR_SPAN = 200
MAX_ELEVATORS = 16

BUILDING_TYPES = ("office", "residential", "hotel", "hospital", "mixed")
ELEVATOR_KEYS = (
    "id",
    "floors",
    "initial_floor",
    "max_weight_kg",
    "max_persons",
    "door_open_s",
    "door_close_s",
    "max_speed_floors_per_s",
    "acceleration_floors_per_s2",
    "boarding_time_s",
)


class ConfigValidator:
    """Checks a parsed ``SimulationConfig`` and builds the ``BuildingConfig``."""

    def validate(self, data: object) -> list[ValidationIssue]:
        """Return every issue found (empty list = valid configuration)."""
        checker = JsonChecker()
        root = checker.object(data, "", required=("seed", "building"))
        if root is not None:
            checker.integer(root, "seed", "")
            if "building" in root:
                self._check_building(checker, root["building"], "building")
        return checker.issues

    def build(self, data: dict) -> BuildingConfig:
        """Validate, then convert; raises ``InvalidInputError`` listing every issue."""
        issues = self.validate(data)
        if issues:
            raise InvalidInputError(issues)
        return BuildingConfig.from_wire(data)

    # --- building level -------------------------------------------------------------------------

    def _check_building(self, checker: JsonChecker, value: object, path: str) -> None:
        building = checker.object(
            value, path, required=("name", "floors", "elevators"), optional=("address", "metadata")
        )
        if building is None:
            return
        checker.string(building, "name", path, min_length=1)
        checker.string(building, "address", path)
        floors = None
        if "floors" in building:
            floors = self._check_floors(checker, building["floors"], join_path(path, "floors"))
        if "metadata" in building:
            self._check_metadata(checker, building["metadata"], join_path(path, "metadata"), floors)
        if "elevators" in building:
            self._check_elevators(checker, building["elevators"], join_path(path, "elevators"), floors)

    def _check_metadata(self, checker: JsonChecker, value: object, path: str, building_floors: FloorSet | None) -> None:
        metadata = checker.object(
            value, path, required=(), optional=("building_type", "lobby_floor", "occupants", "timezone", "notes")
        )
        if metadata is None:
            return
        checker.enum(metadata, "building_type", path, BUILDING_TYPES)
        lobby = checker.integer(metadata, "lobby_floor", path)
        if lobby is not None and building_floors is not None and not building_floors.contains(lobby):
            checker.add(join_path(path, "lobby_floor"), f"floor {lobby} is not a building floor (K§13.7)")
        checker.integer(metadata, "occupants", path, minimum=0)
        checker.string(metadata, "timezone", path)
        checker.string(metadata, "notes", path)

    def _check_elevators(self, checker: JsonChecker, value: object, path: str, building_floors: FloorSet | None) -> None:
        if not isinstance(value, list):
            checker.add(path, "expected an array of elevators")
            return
        if not value:
            checker.add(path, "must contain at least one elevator")
        if len(value) > MAX_ELEVATORS:
            checker.add(path, f"{len(value)} elevators exceed the implementation limit of {MAX_ELEVATORS} (design C9)")
        seen: set[str] = set()
        for i, item in enumerate(value):
            item_path = f"{path}[{i}]"
            elevator_id = self._check_elevator(checker, item, item_path, building_floors)
            if elevator_id is None:
                continue
            if elevator_id in seen:
                checker.add(join_path(item_path, "id"), f"duplicate elevator id '{elevator_id}' (K§13.1)")
            seen.add(elevator_id)

    # --- elevator level -------------------------------------------------------------------------

    def _check_elevator(
        self, checker: JsonChecker, value: object, path: str, building_floors: FloorSet | None
    ) -> str | None:
        """Check one car; return its ID when the ID itself is valid (for the uniqueness rule)."""
        elevator = checker.object(value, path, required=ELEVATOR_KEYS)
        if elevator is None:
            return None
        elevator_id = checker.string(elevator, "id", path, min_length=1)

        floors = None
        if "floors" in elevator:
            floors = self._check_floors(checker, elevator["floors"], join_path(path, "floors"))
        if floors is not None and building_floors is not None:
            outside = [f for f in floors.floors if not building_floors.contains(f)]
            if outside:
                checker.add(join_path(path, "floors"), f"floors {outside} are not building floors (K§13.2)")
        initial = checker.integer(elevator, "initial_floor", path)
        if initial is not None and floors is not None and not floors.contains(initial):
            checker.add(join_path(path, "initial_floor"), f"floor {initial} is not one of the elevator's floors (K§13.3)")

        max_weight = checker.number(elevator, "max_weight_kg", path, exclusive_minimum=0)
        max_persons = checker.integer(elevator, "max_persons", path, minimum=1)
        if max_weight is not None and max_persons is not None and effective_capacity(max_persons, max_weight) < 1:
            checker.add(join_path(path, "max_weight_kg"), "the car cannot carry one 75 kg passenger (D18)")

        checker.number(elevator, "door_open_s", path, minimum=0)
        checker.number(elevator, "door_close_s", path, minimum=0)
        for key in ("max_speed_floors_per_s", "acceleration_floors_per_s2"):
            self._check_rounded_positive(checker, elevator, key, path)
        if "boarding_time_s" in elevator:
            self._check_boarding(checker, elevator["boarding_time_s"], join_path(path, "boarding_time_s"))
        return elevator_id

    def _check_rounded_positive(self, checker: JsonChecker, obj: dict, key: str, parent: str) -> None:
        """D16: speed and acceleration are rounded to 1/1000; a value rounding to 0 is rejected."""
        value = checker.number(obj, key, parent, exclusive_minimum=0)
        if value is not None and to_ms(value) < 1:
            checker.add(join_path(parent, key), f"{value} rounds to 0 at 1/1000 resolution; minimum is 0.001 (D16)")

    def _check_boarding(self, checker: JsonChecker, value: object, path: str) -> None:
        boarding = checker.object(value, path, required=("mean", "std", "min"))
        if boarding is None:
            return
        mean = checker.number(boarding, "mean", path, exclusive_minimum=0)
        checker.number(boarding, "std", path, minimum=0)
        minimum = checker.number(boarding, "min", path, minimum=0)
        if mean is not None and minimum is not None and minimum > mean:
            checker.add(join_path(path, "min"), f"min ({minimum}) must be <= mean ({mean}) (K§13.5)")

    # --- floors (both contract forms, K§3) ------------------------------------------------------

    def _check_floors(self, checker: JsonChecker, value: object, path: str) -> FloorSet | None:
        """Check a ``Floors`` value; return the ``FloorSet`` when it is fully valid."""
        if isinstance(value, dict):
            return self._check_floor_range(checker, value, path)
        if isinstance(value, list):
            return self._check_floor_list(checker, value, path)
        checker.add(path, 'expected a range {"min", "max"} or a list of floors')
        return None

    def _check_floor_range(self, checker: JsonChecker, value: dict, path: str) -> FloorSet | None:
        checker.object(value, path, required=("min", "max"))  # reports missing and extra keys
        low = checker.integer(value, "min", path)
        high = checker.integer(value, "max", path)
        if low is None or high is None:
            return None
        if high < low:
            checker.add(join_path(path, "max"), f"max ({high}) must be >= min ({low}) (K§13.4)")
            return None
        if not self._span_ok(checker, low, high, path):
            return None
        return FloorSet.from_wire(value)

    def _check_floor_list(self, checker: JsonChecker, value: list, path: str) -> FloorSet | None:
        if not value:
            checker.add(path, "must contain at least one floor")
            return None
        floors: set[int] = set()
        valid = True
        for i, item in enumerate(value):
            if not is_integer(item):
                checker.add(f"{path}[{i}]", f"expected an integer, got {json.dumps(item)}")
                valid = False
            elif int(item) in floors:
                checker.add(f"{path}[{i}]", f"duplicate floor {int(item)}")
                valid = False
            else:
                floors.add(int(item))
        if not valid or not self._span_ok(checker, min(floors), max(floors), path):
            return None
        return FloorSet.from_wire(sorted(floors))

    def _span_ok(self, checker: JsonChecker, low: int, high: int, path: str) -> bool:
        """C9 span limit, checked *before* building the set so a huge range is never expanded."""
        if high - low > MAX_FLOOR_SPAN:
            checker.add(path, f"floor span {high - low} exceeds the implementation limit of {MAX_FLOOR_SPAN} (design C9)")
            return False
        return True


def load_config(path: Path) -> BuildingConfig:
    """Read, strictly parse, validate and build a configuration file."""
    source = str(path)
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidInputError([ValidationIssue(source, f"not valid UTF-8: {exc}")]) from exc
    data = loads_strict(text, source)
    issues = ConfigValidator().validate(data)
    if issues:
        raise InvalidInputError(issues, source=source)
    return BuildingConfig.from_wire(data)
