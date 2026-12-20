"""Where a car can still stop (anchor, design 2.3) and in which order it serves its stops (design 2.4).

Both rules are annex A of ``docs/decisions.md`` (D7) refined by clarifications C1, C2 and C4.
They are pure functions of integers, shared by the simulator, the algorithm model and the C++ port.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Sequence

from elevator.core.motion import MotionTable
from elevator.domain.config import FloorSet
from elevator.errors import PlanningError


def sign(x: int) -> int:
    """+1, -1 or 0."""
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0


@dataclass(frozen=True, slots=True)
class MotionState:
    """Either stopped at ``floor``, or moving from ``floor`` (left at ``t0_ms``) toward ``target``."""

    moving: bool
    floor: int
    t0_ms: int = 0
    target: int = 0

    def __post_init__(self) -> None:
        if self.moving and self.target == self.floor:
            raise ValueError("a moving car needs a target different from its departure floor")

    @staticmethod
    def stopped(floor: int) -> MotionState:
        """Idle, doors opening, open or closing at ``floor``."""
        return MotionState(moving=False, floor=floor, t0_ms=0, target=floor)

    @staticmethod
    def moving_from(floor: int, t0_ms: int, target: int) -> MotionState:
        """Left ``floor`` at ``t0_ms``, travelling toward ``target``."""
        return MotionState(moving=True, floor=floor, t0_ms=t0_ms, target=target)


@dataclass(frozen=True, slots=True)
class Anchor:
    """``floor`` = first floor where the car can still stop (``p``), ``direction`` = ``d`` (+1/-1),
    ``stopped`` = the car is (or is forced to be) stopped at ``floor``."""

    floor: int
    direction: int
    stopped: bool

    def __post_init__(self) -> None:
        if self.direction not in (1, -1):
            raise ValueError(f"anchor direction must be +1 or -1, got {self.direction}")


@dataclass(frozen=True, slots=True)
class PlanPassenger:
    """A passenger as the planner sees it; ``seq`` is the global assignment order."""

    pid: str
    src: int
    dst: int
    seq: int

    def __post_init__(self) -> None:
        if self.src == self.dst:
            raise ValueError(f"passenger {self.pid}: src and dst must differ")

    @property
    def direction(self) -> int:
        """Direction of travel: sign(dst - src)."""
        return sign(self.dst - self.src)


@dataclass(frozen=True, slots=True)
class PlannedStop:
    """One planned stop: who leaves (``exits``) then who boards (``boards``), as passenger IDs in seq order."""

    floor: int
    exits: tuple[str, ...]
    boards: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Plan:
    """Ordered stops of one car. ``Plan.EMPTY`` is the plan of a car with nothing to do."""

    stops: tuple[PlannedStop, ...]
    EMPTY: ClassVar[Plan]

    def queue(self) -> list[int]:
        """The floors in visit order: the contract's ``queue`` (K§8)."""
        return [stop.floor for stop in self.stops]

    def is_empty(self) -> bool:
        return not self.stops


# A class cannot hold an instance of itself while it is being defined, so EMPTY is set just after.
Plan.EMPTY = Plan(stops=())


class AnchorResolver:
    """Rules of design 2.3: find ``(p, d, stopped)`` from the motion state at ``now_ms``."""

    @staticmethod
    def resolve(
        state: MotionState,
        now_ms: int,
        table: MotionTable,
        floors: FloorSet,
        reference_queue: Sequence[int],
        newcomer: PlanPassenger | None,
    ) -> Anchor:
        """``reference_queue`` = queue of the caller's last plan before the change being applied;
        ``newcomer`` = passenger being added now, if any (it only influences ``d`` of a stopped car)."""
        if not state.moving:
            return AnchorResolver._stopped_at(state.floor, reference_queue, newcomer)

        distance = abs(state.target - state.floor)
        elapsed = now_ms - state.t0_ms
        if elapsed >= table.travel_ms(distance):
            # [C2] The car has physically arrived: it is stopped at its target.
            return AnchorResolver._stopped_at(state.target, reference_queue, newcomer)

        direction = sign(state.target - state.floor)
        if elapsed > table.brake_ms(distance):
            # [C2] Braking toward the target has begun: the target is a forced stop.
            return Anchor(floor=state.target, direction=direction, stopped=True)

        # First served floor ahead whose braking point has not been passed yet.
        # k = distance always qualifies (checked above), so the loop always returns.
        for k in range(1, distance + 1):
            floor = state.floor + direction * k
            if floors.contains(floor) and elapsed <= table.brake_ms(k):
                return Anchor(floor=floor, direction=direction, stopped=False)
        raise PlanningError("no reachable floor found for a moving car (bug guard)")

    @staticmethod
    def _stopped_at(floor: int, reference_queue: Sequence[int], newcomer: PlanPassenger | None) -> Anchor:
        """Rule 2: direction toward the first other floor of the reference queue, else toward the
        newcomer's ``src`` (or its ``dst`` when ``src`` is this floor), else up [C4]."""
        for queued in reference_queue:
            if queued != floor:
                return Anchor(floor=floor, direction=sign(queued - floor), stopped=True)
        if newcomer is not None:
            if newcomer.src != floor:
                return Anchor(floor=floor, direction=sign(newcomer.src - floor), stopped=True)
            return Anchor(floor=floor, direction=sign(newcomer.dst - floor), stopped=True)
        return Anchor(floor=floor, direction=1, stopped=True)


class StopPlanner:
    """Rules of design 2.4: three sweeps in directions ``d``, ``-d``, ``d`` (annex A, D7)."""

    @staticmethod
    def plan(anchor: Anchor, riders: Sequence[PlanPassenger], waiting: Sequence[PlanPassenger]) -> Plan:
        """Build the plan from scratch (never patched, D7). Raises ``PlanningError`` if a passenger
        is left after the three passes, which the rules make impossible (bug guard)."""
        # Work on copies sorted by assignment order: exits and boards are listed in seq order.
        riders_left = sorted(riders, key=StopPlanner._seq)
        waiting_left = sorted(waiting, key=StopPlanner._seq)
        stops: list[PlannedStop] = []
        directions = (anchor.direction, -anchor.direction, anchor.direction)
        for pass_index, direction in enumerate(directions):
            for floor in StopPlanner._pass_floors(pass_index, direction, anchor, riders_left, waiting_left):
                exits = [r for r in riders_left if r.dst == floor]
                # Everyone waiting here boards, whatever their direction (D7).
                boards = [w for w in waiting_left if w.src == floor]
                riders_left = sorted([r for r in riders_left if r.dst != floor] + boards, key=StopPlanner._seq)
                waiting_left = [w for w in waiting_left if w.src != floor]
                stops.append(PlannedStop(floor, tuple(r.pid for r in exits), tuple(w.pid for w in boards)))
        if riders_left or waiting_left:
            left = [p.pid for p in riders_left + waiting_left]
            raise PlanningError(f"passengers left after three passes: {left}")
        return Plan(stops=tuple(stops))

    @staticmethod
    def _pass_floors(
        pass_index: int,
        direction: int,
        anchor: Anchor,
        riders: Sequence[PlanPassenger],
        waiting: Sequence[PlanPassenger],
    ) -> list[int]:
        """Floors visited by one pass, in travel order. Only pass 1 filters by position."""
        x = anchor.floor
        first_pass = pass_index == 0
        floors: set[int] = set()
        for rider in riders:
            if not first_pass or (rider.dst - x) * direction >= 0:
                floors.add(rider.dst)
        for passenger in waiting:
            if passenger.direction == direction and (not first_pass or (passenger.src - x) * direction >= 0):
                floors.add(passenger.src)
                floors.add(passenger.dst)
            if first_pass and anchor.stopped and passenger.src == anchor.floor:
                # [C1] A stopped car takes everyone waiting at its floor first, whatever their direction.
                floors.add(passenger.src)
        return sorted(floors, reverse=direction < 0)

    @staticmethod
    def _seq(passenger: PlanPassenger) -> int:
        return passenger.seq
