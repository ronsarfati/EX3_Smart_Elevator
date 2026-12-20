"""Configuration value objects (K§3-K§7), with every time already rounded to milliseconds (D16).

The ``from_wire`` constructors convert contract JSON to these objects and assume the data has been
validated first: ``ConfigValidator.build`` (``elevator/files/config_validator.py``) is the normal
way to obtain a ``BuildingConfig`` from a file.
"""

from __future__ import annotations

import copy
import math
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from typing import Any

from elevator.errors import UnknownElevatorError
from elevator.timeutil import to_ms

# D18: the contract gives no passenger weight, so every passenger weighs 75 kg.
PASSENGER_KG = 75


def effective_capacity(max_persons: int, max_weight_kg: float) -> int:
    """Persons a car can carry: ``min(max_persons, floor(max_weight_kg / 75))`` (D18)."""
    return min(max_persons, math.floor(max_weight_kg / PASSENGER_KG))


@dataclass(frozen=True, slots=True)
class FloorSet:
    """A sorted, non-empty set of floors, built from either contract form (K§3)."""

    floors: tuple[int, ...]

    def __post_init__(self) -> None:
        if not self.floors:
            raise ValueError("a FloorSet needs at least one floor")
        if any(a >= b for a, b in zip(self.floors, self.floors[1:])):
            raise ValueError(f"floors must be sorted and unique: {self.floors}")

    @staticmethod
    def from_wire(data: dict | list) -> FloorSet:
        """``{"min": a, "max": b}`` (inclusive range) or ``[f1, f2, ...]`` (explicit list)."""
        if isinstance(data, dict):
            return FloorSet(tuple(range(int(data["min"]), int(data["max"]) + 1)))
        return FloorSet(tuple(sorted({int(f) for f in data})))

    def contains(self, floor: int) -> bool:
        """True when ``floor`` belongs to the set (binary search on the sorted tuple)."""
        i = bisect_left(self.floors, floor)
        return i < len(self.floors) and self.floors[i] == floor

    def min(self) -> int:
        return self.floors[0]

    def max(self) -> int:
        return self.floors[-1]

    def span(self) -> int:
        """Highest minus lowest floor: the size of the motion table minus one (design 2.2)."""
        return self.floors[-1] - self.floors[0]


@dataclass(frozen=True, slots=True)
class BoardingSpec:
    """Boarding time of one passenger (normal law, lower bound), in ms (K§7, D20)."""

    mean_ms: int
    std_ms: int
    min_ms: int

    def __post_init__(self) -> None:
        if self.min_ms > self.mean_ms:
            raise ValueError("boarding min must be <= mean (K§13.5)")


@dataclass(frozen=True, slots=True)
class ElevatorSpec:
    """Static data of one car, converted to integers (D16) with its effective capacity (D18)."""

    id: str
    floors: FloorSet
    initial_floor: int
    capacity: int
    door_open_ms: int
    door_close_ms: int
    speed_milli: int
    accel_milli: int
    boarding: BoardingSpec
    max_persons: int
    max_weight_kg: float

    def __post_init__(self) -> None:
        if self.capacity < 1:
            raise ValueError(f"elevator {self.id} cannot carry one passenger (D18)")
        if not self.floors.contains(self.initial_floor):
            raise ValueError(f"elevator {self.id}: initial floor is not one of its floors (K§13.3)")

    @staticmethod
    def from_wire(data: dict) -> ElevatorSpec:
        """Build from a validated contract ``Elevator`` object."""
        boarding = data["boarding_time_s"]
        max_persons = int(data["max_persons"])
        max_weight_kg = float(data["max_weight_kg"])
        return ElevatorSpec(
            id=data["id"],
            floors=FloorSet.from_wire(data["floors"]),
            initial_floor=int(data["initial_floor"]),
            capacity=effective_capacity(max_persons, max_weight_kg),
            door_open_ms=to_ms(data["door_open_s"]),
            door_close_ms=to_ms(data["door_close_s"]),
            speed_milli=to_ms(data["max_speed_floors_per_s"]),
            accel_milli=to_ms(data["acceleration_floors_per_s2"]),
            boarding=BoardingSpec(
                mean_ms=to_ms(boarding["mean"]),
                std_ms=to_ms(boarding["std"]),
                min_ms=to_ms(boarding["min"]),
            ),
            max_persons=max_persons,
            max_weight_kg=max_weight_kg,
        )

    def serves_floor(self, floor: int) -> bool:
        return self.floors.contains(floor)

    def serves(self, src: int, dst: int) -> bool:
        """True when the car stops at both floors of a trip (K§13.6, K§13.8)."""
        return self.floors.contains(src) and self.floors.contains(dst)


def resolve_lobby(building: dict, floors: FloorSet) -> int:
    """Lobby rule of D19: ``metadata.lobby_floor``, else 0 if it is a floor, else the lowest floor."""
    metadata = building.get("metadata", {})
    if "lobby_floor" in metadata:
        return int(metadata["lobby_floor"])
    return 0 if floors.contains(0) else floors.min()


@dataclass(frozen=True, slots=True)
class BuildingConfig:
    """A validated simulation configuration. ``raw`` keeps the original JSON (sent to the ESP)."""

    seed: int
    name: str
    floors: FloorSet
    lobby_floor: int
    elevators: tuple[ElevatorSpec, ...]
    # A dict cannot be hashed: keep it out of the generated __hash__ (equality still uses it).
    raw: dict[str, Any] = field(hash=False, repr=False)

    def __post_init__(self) -> None:
        ids = [e.id for e in self.elevators]
        if len(set(ids)) != len(ids):
            raise ValueError("elevator IDs must be unique (K§13.1)")

    @staticmethod
    def from_wire(data: dict) -> BuildingConfig:
        """Build from a validated contract ``SimulationConfig``; ``raw`` is a private deep copy."""
        building = data["building"]
        floors = FloorSet.from_wire(building["floors"])
        return BuildingConfig(
            seed=int(data["seed"]),
            name=building["name"],
            floors=floors,
            lobby_floor=resolve_lobby(building, floors),
            elevators=tuple(ElevatorSpec.from_wire(e) for e in building["elevators"]),
            raw=copy.deepcopy(data),
        )

    def index_of(self, elevator_id: str) -> int:
        """Position of the car in config order (the tie-breaker everywhere, D16, D22)."""
        for index, spec in enumerate(self.elevators):
            if spec.id == elevator_id:
                return index
        raise UnknownElevatorError(f"unknown elevator '{elevator_id}'")

    def elevator(self, elevator_id: str) -> ElevatorSpec:
        return self.elevators[self.index_of(elevator_id)]

    def servable(self, src: int, dst: int) -> bool:
        """True when at least one car serves both floors (K§13.6)."""
        return any(spec.serves(src, dst) for spec in self.elevators)

    def with_seed(self, seed: int) -> BuildingConfig:
        """Same configuration with another seed (D20: experiment seeds replace the file's seed)."""
        raw = copy.deepcopy(self.raw)
        raw["seed"] = seed
        return replace(self, seed=seed, raw=raw)
