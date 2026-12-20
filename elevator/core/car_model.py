"""The algorithm's belief about one car (design 2.5) and its evaluation of a request (design 2.7).

The model is changed only by ``assign`` (a committed passenger) and ``apply_state`` (a state report,
annex B). Its plan is always recomputed from the passenger lists, never patched (D7).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass

from elevator.core.motion import MotionTable
from elevator.core.phase import ModelPhase
from elevator.core.planner import Anchor, AnchorResolver, MotionState, Plan, PlanPassenger, StopPlanner
from elevator.core.timeline import Timeline, TimelineEstimator
from elevator.domain.config import ElevatorSpec
from elevator.domain.messages import ElevatorState, Request

__all__ = ["CarEvaluation", "CarModel", "ModelPhase"]


@dataclass(frozen=True, slots=True)
class CarEvaluation:
    """One car's evaluation of one request. A non-eligible car has ``None`` numbers and an empty queue."""

    elevator_id: str
    eligible: bool
    capacity_ok: bool
    cost_ms: int | None
    distance: int | None
    arrival_ms: int | None
    queue: tuple[int, ...]

    @staticmethod
    def not_eligible(elevator_id: str) -> CarEvaluation:
        """The car does not serve both floors of the request."""
        return CarEvaluation(elevator_id, False, False, None, None, None, ())

    def to_wire(self) -> dict:
        """Dictionary of design 7.1 (``cars[]`` of a DECISION), integers only."""
        return {
            "elevator_id": self.elevator_id,
            "eligible": self.eligible,
            "capacity_ok": self.capacity_ok,
            "cost_ms": self.cost_ms,
            "distance": self.distance,
            "arrival_ms": self.arrival_ms,
            "queue": list(self.queue),
        }


class CarModel:
    """What the allocator believes about one car (R52): phase, passengers and planned stops."""

    def __init__(self, spec: ElevatorSpec, table: MotionTable) -> None:
        self._spec = spec
        self._table = table
        # Initial state (R45): idle at the initial floor since time 0, nobody assigned.
        self._phase = ModelPhase.IDLE
        self._floor = spec.initial_floor
        self._t0_ms = 0
        self._target = spec.initial_floor
        self._t_open_ms = 0
        self._exchange_end_ms = 0
        # Both lists are kept in assignment order (seq).
        self._riders: list[PlanPassenger] = []
        self._waiting: list[PlanPassenger] = []
        self._plan: Plan = Plan.EMPTY
        self._last_state: ElevatorState | None = None
        self._queue_mismatches = 0
        self._persons_mismatches = 0

    # ----- read-only properties (used by TimelineEstimator and by tests) -----

    @property
    def elevator_id(self) -> str:
        return self._spec.id

    @property
    def spec(self) -> ElevatorSpec:
        return self._spec

    @property
    def table(self) -> MotionTable:
        return self._table

    @property
    def phase(self) -> ModelPhase:
        return self._phase

    @property
    def floor(self) -> int:
        """Current floor when stopped; departure floor when ``MOVING``."""
        return self._floor

    @property
    def t0_ms(self) -> int:
        """Idle since (``IDLE``) or departure time (``MOVING``)."""
        return self._t0_ms

    @property
    def target(self) -> int:
        return self._target

    @property
    def t_open_ms(self) -> int:
        return self._t_open_ms

    @property
    def exchange_end_ms(self) -> int:
        return self._exchange_end_ms

    @property
    def riders(self) -> tuple[PlanPassenger, ...]:
        return tuple(self._riders)

    @property
    def waiting(self) -> tuple[PlanPassenger, ...]:
        return tuple(self._waiting)

    @property
    def plan(self) -> Plan:
        return self._plan

    @property
    def queue_mismatches(self) -> int:
        """State reports whose queue differed from the plan (zero when every ``std`` is 0, D15)."""
        return self._queue_mismatches

    @property
    def persons_mismatches(self) -> int:
        """Departure reports whose ``persons`` differed from the model's rider count (counted only)."""
        return self._persons_mismatches

    # ----- queries -----

    def motion_state(self) -> MotionState:
        if self._phase is ModelPhase.MOVING:
            return MotionState.moving_from(self._floor, self._t0_ms, self._target)
        return MotionState.stopped(self._floor)

    def first_reachable_floor(self, now_ms: int) -> int:
        """``p`` of the anchor at ``now_ms`` (used by the nearest-car method, D22)."""
        return self._anchor(now_ms, None).floor

    def evaluate(self, request: Request, seq: int) -> CarEvaluation:
        """Cost of adding ``request`` to this car (annex C, design 2.7). Does not change ``self``."""
        if not self._spec.serves(request.src, request.dst):
            return CarEvaluation.not_eligible(self.elevator_id)
        now = request.time_ms
        before = TimelineEstimator.estimate(self, self._compute_plan(now, None), now)
        trial = self.copy()
        trial.assign(request, seq)
        after = TimelineEstimator.estimate(trial, trial.plan, now)
        arrival = after.dropoff_ms[request.request_id]
        return CarEvaluation(
            elevator_id=self.elevator_id,
            eligible=True,
            capacity_ok=after.capacity_ok,
            cost_ms=(arrival - now) + self._added_delay(before, after),
            distance=abs(self.first_reachable_floor(now) - request.src),
            arrival_ms=arrival,
            queue=tuple(trial.plan.queue()),
        )

    def copy(self) -> CarModel:
        """Independent copy: immutable parts (spec, table, plan, passengers) are shared, lists duplicated."""
        clone = copy.copy(self)
        clone._riders = list(self._riders)
        clone._waiting = list(self._waiting)
        return clone

    def snapshot(self) -> dict:
        """Dictionary of design 7.1 (``CAR_SNAPSHOT``); fields that do not apply to the phase are ``None``."""
        phase = self._phase
        return {
            "elevator_id": self.elevator_id,
            "phase": phase.value,
            "floor": self._floor,
            "t0_ms": self._t0_ms if phase in (ModelPhase.IDLE, ModelPhase.MOVING) else None,
            "target": self._target if phase is ModelPhase.MOVING else None,
            "t_open_ms": self._t_open_ms if phase in (ModelPhase.OPENING, ModelPhase.AT_FLOOR) else None,
            "exchange_end_ms": self._exchange_end_ms if phase is ModelPhase.AT_FLOOR else None,
            "queue": self._plan.queue(),
            "riders": [p.pid for p in self._riders],
            "waiting": [p.pid for p in self._waiting],
            "queue_mismatches": self._queue_mismatches,
            "persons_mismatches": self._persons_mismatches,
        }

    # ----- changes -----

    def assign(self, request: Request, seq: int) -> None:
        """A passenger is committed to this car (design 2.5 ``assign``; [C3] applies annex B at once)."""
        now = request.time_ms
        newcomer = PlanPassenger(pid=request.request_id, src=request.src, dst=request.dst, seq=seq)
        if (
            self._phase is ModelPhase.AT_FLOOR
            and newcomer.src == self._floor
            and now < self._exchange_end_ms
            and self._has_room()
        ):
            # Rule 1: doors still open, the newcomer boards now (D21).
            self._riders.append(newcomer)  # largest seq so far: the list stays in seq order
            self._exchange_end_ms += self._spec.boarding.mean_ms
            self._replan(now, newcomer)
            return

        self._waiting.append(newcomer)
        self._replan(now, newcomer)
        first_floor = self._plan.stops[0].floor  # never empty: the newcomer is in it
        if self._phase is ModelPhase.IDLE:
            if first_floor == self._floor:
                self._start_opening(now)
            else:
                self._start_moving(self._floor, now, first_floor)
        elif self._phase is ModelPhase.AT_FLOOR and first_floor == self._floor and self._has_room():
            # Doors assumed closing: they reopen (D21).
            self._start_opening(now)
        elif self._phase is ModelPhase.MOVING and first_floor != self._target:
            # A nearer stop is always reachable (the anchor allows it only before braking, 2.3).
            self._target = first_floor

    def apply_state(self, state: ElevatorState) -> None:
        """Learn from a state report (annex B, design 2.5 ``apply_state``)."""
        if state == self._last_state:
            return  # exact duplicate of the last report of this car
        self._last_state = state
        t = state.time_ms
        f = state.floor
        q = list(state.queue)
        if q and q[0] == f:
            self._doors_open(t, f, q)
        elif q:
            self._departure(t, f, q, state.persons)
        else:
            self._closed_idle(t, f)

    # ----- private helpers -----

    def _doors_open(self, t: int, f: int, q: list[int]) -> None:
        """Doors fully open at ``f``: riders for ``f`` leave, waiting passengers at ``f`` board up to capacity."""
        exits = [p for p in self._riders if p.dst == f]
        self._riders = [p for p in self._riders if p.dst != f]
        boards = self._board_or_forget(f)
        self._phase = ModelPhase.AT_FLOOR
        self._floor = f
        self._t_open_ms = t
        self._exchange_end_ms = t + (len(exits) + len(boards)) * self._spec.boarding.mean_ms
        self._replan(t, None)
        if self._plan.queue() != q[1:]:
            self._queue_mismatches += 1

    def _departure(self, t: int, f: int, q: list[int], persons: int | None) -> None:
        """The car leaves ``f`` toward ``q[0]``; late passengers at ``f`` board or are forgotten [C5]."""
        self._board_or_forget(f)
        self._start_moving(f, t, q[0])
        self._replan(t, None)
        if self._plan.queue() != q:
            self._queue_mismatches += 1
        if persons is not None and persons != len(self._riders):
            self._persons_mismatches += 1  # counted, never corrected

    def _closed_idle(self, t: int, f: int) -> None:
        """Doors closed at ``f`` with nothing to do."""
        self._board_or_forget(f)
        self._phase = ModelPhase.IDLE
        self._floor = f
        self._t0_ms = t
        self._replan(t, None)
        if not self._plan.is_empty():
            self._queue_mismatches += 1

    def _board_or_forget(self, f: int) -> list[PlanPassenger]:
        """Waiting passengers at ``f`` board in seq order while there is room; the others are
        forgotten (refused by the car, a retry request will come, D8). Returns those who boarded."""
        boards: list[PlanPassenger] = []
        remaining: list[PlanPassenger] = []
        for passenger in self._waiting:
            if passenger.src != f:
                remaining.append(passenger)
            elif self._has_room():
                self._riders.append(passenger)
                boards.append(passenger)
            # else: forgotten
        self._waiting = remaining
        # A late boarder may have a smaller seq than a rider already inside: restore seq order.
        self._riders.sort(key=lambda p: p.seq)
        return boards

    def _start_opening(self, now: int) -> None:
        self._phase = ModelPhase.OPENING
        self._t_open_ms = now + self._spec.door_open_ms

    def _start_moving(self, floor: int, t0: int, target: int) -> None:
        self._phase = ModelPhase.MOVING
        self._floor = floor
        self._t0_ms = t0
        self._target = target

    def _has_room(self) -> bool:
        return len(self._riders) < self._spec.capacity

    def _anchor(self, now: int, newcomer: PlanPassenger | None) -> Anchor:
        # The reference queue is the last plan held before the change being applied (design 2.3).
        return AnchorResolver.resolve(
            self.motion_state(), now, self._table, self._spec.floors, self._plan.queue(), newcomer
        )

    def _compute_plan(self, now: int, newcomer: PlanPassenger | None) -> Plan:
        return StopPlanner.plan(self._anchor(now, newcomer), self._riders, self._waiting)

    def _replan(self, now: int, newcomer: PlanPassenger | None) -> None:
        self._plan = self._compute_plan(now, newcomer)

    @staticmethod
    def _added_delay(before: Timeline, after: Timeline) -> int:
        """Sum of the arrival delays imposed on the passengers already assigned (annex C)."""
        total = 0
        for pid, arrival_before in before.dropoff_ms.items():
            total += after.dropoff_ms[pid] - arrival_before
        return total
