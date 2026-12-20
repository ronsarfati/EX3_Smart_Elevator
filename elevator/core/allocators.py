"""The allocation interface and the three methods (design 2.8, D3, D10, D17, D22).

``Allocator`` separates ``choose`` (pure: what would you pick?) from ``commit`` (the passenger is
really given to a car), so the ESP's choice can be committed into the PC model (D10).
``FleetAllocator`` is a Template Method: the methods share the model, the capacity filter and the
evaluation, and differ only in ``_pick``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Sequence

from elevator.core.car_model import CarEvaluation
from elevator.core.fleet import FleetModel
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import ElevatorState, Request
from elevator.errors import NotConfiguredError

DECISION_SOURCES = ("pc", "esp", "pc_fallback")


@dataclass(frozen=True, slots=True)
class Decision:
    """Result of ``choose``. ``source``, ``local_elevator_id`` and ``rtt_ms`` are filled by the ESP
    allocator (T19) and are not part of the compared wire form."""

    request_id: str
    elevator_id: str
    overflow: bool
    evaluations: tuple[CarEvaluation, ...]
    source: str = "pc"
    local_elevator_id: str | None = None
    rtt_ms: float | None = None

    def __post_init__(self) -> None:
        if self.source not in DECISION_SOURCES:
            raise ValueError(f"decision source must be one of {DECISION_SOURCES}, got {self.source!r}")

    def to_wire(self) -> dict:
        """``DECISION`` of design 7.1 (integers only, compared with the C++ core)."""
        return {
            "request_id": self.request_id,
            "elevator_id": self.elevator_id,
            "overflow": self.overflow,
            "cars": [evaluation.to_wire() for evaluation in self.evaluations],
        }


class Allocator(ABC):
    """The one allocation interface used by the simulator (dependency inversion)."""

    name: str

    @abstractmethod
    def configure(self, config: BuildingConfig) -> None:
        """Reset everything for a new building."""

    @abstractmethod
    def on_state(self, state: ElevatorState) -> None:
        """Learn from a car's state report."""

    @abstractmethod
    def choose(self, request: Request) -> Decision:
        """Pick a car for ``request`` without changing the model."""

    @abstractmethod
    def commit(self, request: Request, elevator_id: str) -> None:
        """Give ``request`` to ``elevator_id`` (called right after ``choose``)."""

    @abstractmethod
    def stats(self) -> dict:
        """Counters for reports."""


class FleetAllocator(Allocator):
    """Shared logic of the three local methods; subclasses only define ``_pick``."""

    def __init__(self) -> None:
        self._fleet: FleetModel | None = None

    @property
    def fleet(self) -> FleetModel:
        if self._fleet is None:
            raise NotConfiguredError(f"allocator '{self.name}' used before configure()")
        return self._fleet

    def configure(self, config: BuildingConfig) -> None:
        self._fleet = FleetModel(config)

    def on_state(self, state: ElevatorState) -> None:
        self.fleet.apply_state(state)

    def choose(self, request: Request) -> Decision:
        evaluations = self.fleet.evaluate(request)
        candidates, overflow = self.fleet.candidates(evaluations)
        chosen = self._pick(request, candidates)
        return Decision(request.request_id, chosen.elevator_id, overflow, evaluations)

    def commit(self, request: Request, elevator_id: str) -> None:
        self.fleet.assign(request, elevator_id)
        self._after_commit(elevator_id)

    def stats(self) -> dict:
        return self.fleet.stats()

    @abstractmethod
    def _pick(self, request: Request, candidates: Sequence[CarEvaluation]) -> CarEvaluation:
        """Choose among ``candidates`` (non-empty, in configuration order)."""

    def _after_commit(self, elevator_id: str) -> None:
        """Hook called after every commit (default: nothing)."""

    @staticmethod
    def _first_minimum(candidates: Sequence[CarEvaluation], key: Callable[[CarEvaluation], int]) -> CarEvaluation:
        """Candidate with the smallest key; on equal keys the first one, i.e. configuration order (D16)."""
        best = candidates[0]
        for candidate in candidates[1:]:
            if key(candidate) < key(best):
                best = candidate
        return best


class CostAllocator(FleetAllocator):
    """Least added total time (D3, annex C)."""

    name = "cost"

    def _pick(self, request: Request, candidates: Sequence[CarEvaluation]) -> CarEvaluation:
        return self._first_minimum(candidates, lambda e: e.cost_ms)


class NearestAllocator(FleetAllocator):
    """Smallest distance from the car's first reachable floor to ``src`` (D22)."""

    name = "nearest"

    def _pick(self, request: Request, candidates: Sequence[CarEvaluation]) -> CarEvaluation:
        return self._first_minimum(candidates, lambda e: e.distance)


class RoundRobinAllocator(FleetAllocator):
    """First candidate after the last committed car in configuration order, else the first (D22)."""

    name = "round_robin"

    def __init__(self) -> None:
        super().__init__()
        self._last_index = -1  # configuration index of the last committed car; -1 = none yet

    def configure(self, config: BuildingConfig) -> None:
        super().configure(config)
        self._last_index = -1

    def _pick(self, request: Request, candidates: Sequence[CarEvaluation]) -> CarEvaluation:
        for candidate in candidates:
            if self.fleet.config.index_of(candidate.elevator_id) > self._last_index:
                return candidate
        return candidates[0]

    def _after_commit(self, elevator_id: str) -> None:
        # Follows the committed car, also when it was chosen by someone else (the ESP, D10).
        self._last_index = self.fleet.config.index_of(elevator_id)


_METHODS: dict[str, type[FleetAllocator]] = {
    CostAllocator.name: CostAllocator,
    RoundRobinAllocator.name: RoundRobinAllocator,
    NearestAllocator.name: NearestAllocator,
}


def make_allocator(method: str) -> FleetAllocator:
    """New, not yet configured allocator for ``cost``, ``round_robin`` or ``nearest``."""
    if method not in _METHODS:
        raise ValueError(f"unknown allocation method '{method}' (expected one of {', '.join(_METHODS)})")
    return _METHODS[method]()
