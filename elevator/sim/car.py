"""The physical car of the simulator (design 2.9, annex B, D15, D21).

``SimCar`` is the *real* car, as opposed to ``CarModel`` (what the algorithm believes). Both use the
same ``AnchorResolver`` and ``StopPlanner`` (composition, not inheritance), so with every boarding
``std`` at 0 the plan reported by the car is exactly the plan the algorithm computes (D15).

The car never touches the engine: every method returns a list of effects (rows, events to schedule,
state messages, retries) that the engine applies in emission order.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

from elevator.core.motion import MotionTable
from elevator.core.planner import AnchorResolver, MotionState, Plan, StopPlanner, sign
from elevator.domain.config import PASSENGER_KG, ElevatorSpec
from elevator.domain.messages import ElevatorState
from elevator.errors import SimulationError
from elevator.sim.effects import Effect, PassengerEvent, RetryNeeded, ScheduleEvent, StateReport
from elevator.sim.events import Event, EventKind
from elevator.sim.passenger import Passenger, PassengerState

# D9: the "door blocked" button keeps the doors open this much longer.
HOLD_DOOR_MS = 5000


class SimPhase(Enum):
    IDLE = "IDLE"  # doors closed at ``floor``, nothing to do (no pending event)
    MOVING = "MOVING"  # left ``floor`` at ``t0_ms`` toward ``target``; ARRIVAL pending
    OPENING = "OPENING"  # doors opening at ``floor``; DOORS_OPENED pending
    OPEN = "OPEN"  # passengers exchanging until ``exchange_end_ms``; CLOSE_START pending
    CLOSING = "CLOSING"  # doors closing at ``floor``; CLOSED pending


# Door position shown in the GUI for each phase.
_DOORS = {
    SimPhase.IDLE: "closed",
    SimPhase.MOVING: "closed",
    SimPhase.OPENING: "opening",
    SimPhase.OPEN: "open",
    SimPhase.CLOSING: "closing",
}


@dataclass(frozen=True, slots=True)
class CarView:
    """Display data of one car (D9 sensor panel). Position and speed are floats for display only."""

    elevator_id: str
    position: float
    floor: int
    direction: int
    speed: float
    phase: str
    doors: str
    persons: int
    load_kg: float
    capacity: int
    queue: tuple[int, ...]
    riders: tuple[Passenger, ...]


class SimCar:
    """Physics, doors and passengers of one car (design 2.9)."""

    def __init__(self, spec: ElevatorSpec, table: MotionTable, index: int) -> None:
        self._spec = spec
        self._table = table
        self._index = index  # configuration index (orders car events at equal times, design 2.10)
        # Initial state (R45): idle, doors closed, at the initial floor, empty.
        self._phase = SimPhase.IDLE
        self._epoch = 0  # incremented at every (re)schedule; events with an older epoch are stale
        self._floor = spec.initial_floor  # current floor, or departure floor while MOVING
        self._t0_ms = 0  # departure time while MOVING
        self._target = spec.initial_floor
        self._exchange_end_ms = 0
        # Lists are kept in assignment order (seq). ``refused`` passengers are never planned.
        self._riders: list[Passenger] = []
        self._waiting: list[Passenger] = []
        self._refused: list[Passenger] = []
        self._plan: Plan = Plan.EMPTY

    # ----- read-only properties -----

    @property
    def spec(self) -> ElevatorSpec:
        return self._spec

    @property
    def index(self) -> int:
        return self._index

    @property
    def phase(self) -> SimPhase:
        return self._phase

    @property
    def epoch(self) -> int:
        return self._epoch

    @property
    def floor(self) -> int:
        return self._floor

    @property
    def target(self) -> int:
        return self._target

    @property
    def exchange_end_ms(self) -> int:
        return self._exchange_end_ms

    @property
    def riders(self) -> tuple[Passenger, ...]:
        return tuple(self._riders)

    @property
    def waiting(self) -> tuple[Passenger, ...]:
        return tuple(self._waiting)

    @property
    def refused(self) -> tuple[Passenger, ...]:
        return tuple(self._refused)

    @property
    def plan(self) -> Plan:
        return self._plan

    def persons(self) -> int:
        return len(self._riders)

    def queue(self) -> list[int]:
        """The queue as reported (annex B): once the doors have opened, the current floor stays first
        until departure, although it has left the planned queue."""
        if self._phase in (SimPhase.OPEN, SimPhase.CLOSING):
            return [self._floor] + self._plan.queue()
        return self._plan.queue()

    # ----- inputs -----

    def assign(self, passenger: Passenger, now_ms: int) -> list[Effect]:
        """A passenger has been committed to this car at ``now_ms`` (table of design 2.9)."""
        at_this_floor = passenger.src == self._floor
        if self._phase is SimPhase.OPEN and at_this_floor:
            return self._join_open_doors(passenger, now_ms)
        if self._phase is SimPhase.CLOSING and at_this_floor and self._is_full():
            return self._refuse(passenger)  # a full car does not reopen (D21)

        self._waiting.append(passenger)
        self._replan(now_ms, passenger)
        first = self._plan.stops[0].floor  # never empty: the newcomer is in the plan
        if self._phase is SimPhase.CLOSING and at_this_floor:
            # Doors reopen for the newcomer (D21); [C1] puts this floor first in the plan.
            return self._start_opening(now_ms)
        if self._phase is SimPhase.IDLE:
            # Annex B: an idle car opens at once for its own floor, otherwise it departs at once.
            return self._start_opening(now_ms) if first == self._floor else self._depart(now_ms)
        if self._phase is SimPhase.MOVING and first != self._target:
            # The anchor only allows a floor whose braking point is not passed (design 2.3).
            self._target = first
            arrival = self._t0_ms + self._table.travel_ms(abs(first - self._floor))
            return [self._schedule(EventKind.ARRIVAL, arrival)]
        return []

    def handle(self, event: Event) -> list[Effect]:
        """Apply one of this car's events; an event with an old epoch was cancelled and is ignored."""
        if event.epoch != self._epoch:
            return []
        t = event.time_ms
        if event.kind is EventKind.ARRIVAL:
            return self._arrive(t)
        if event.kind is EventKind.DOORS_OPENED:
            return self._doors_opened(t)
        if event.kind is EventKind.CLOSE_START:
            self._phase = SimPhase.CLOSING
            return [self._schedule(EventKind.CLOSED, t + self._spec.door_close_ms)]
        if event.kind is EventKind.CLOSED:
            return self._closed(t)
        raise SimulationError(f"car {self._spec.id} cannot handle event {event.kind.value}")

    def hold_door(self, now_ms: int) -> list[Effect]:
        """D9 "door blocked" button: only while the doors are open; returns ``[]`` otherwise."""
        if self._phase is not SimPhase.OPEN:
            return []
        self._exchange_end_ms += HOLD_DOOR_MS
        return [self._schedule(EventKind.CLOSE_START, self._exchange_end_ms)]

    def view(self, now_ms: int) -> CarView:
        """Display data at ``now_ms`` (GUI panel)."""
        position, speed = self._position_and_speed(now_ms)
        queue = self.queue()
        if self._phase is SimPhase.MOVING:
            direction = sign(self._target - self._floor)
        else:
            direction = next((sign(f - self._floor) for f in queue if f != self._floor), 0)
        return CarView(
            elevator_id=self._spec.id,
            position=position,
            floor=self._floor,
            direction=direction,
            speed=speed,
            phase=self._phase.value,
            doors=_DOORS[self._phase],
            persons=self.persons(),
            load_kg=float(PASSENGER_KG * self.persons()),
            capacity=self._spec.capacity,
            queue=tuple(queue),
            riders=tuple(self._riders),
        )

    # ----- transitions -----

    def _join_open_doors(self, passenger: Passenger, now: int) -> list[Effect]:
        """Assigned while the doors are open at its floor: boards now, PICKUP at the request time (D21)."""
        if self._is_full():
            return self._refuse(passenger)
        self._board(passenger)
        self._exchange_end_ms += passenger.boarding_ms
        self._replan(now, passenger)
        return [
            PassengerEvent("PICKUP", passenger, now, self._floor),
            self._schedule(EventKind.CLOSE_START, self._exchange_end_ms),
        ]

    def _arrive(self, t: int) -> list[Effect]:
        self._floor = self._target
        return self._start_opening(t)

    def _doors_opened(self, t: int) -> list[Effect]:
        """Exits first, then entries in assignment order up to capacity; the others are refused."""
        f = self._floor
        effects: list[Effect] = []
        exits = [p for p in self._riders if p.dst == f]
        self._riders = [p for p in self._riders if p.dst != f]
        for passenger in exits:
            passenger.state = PassengerState.DELIVERED
            effects.append(PassengerEvent("DROPOFF", passenger, t, f))
        boards: list[Passenger] = []
        for passenger in [p for p in self._waiting if p.src == f]:
            if self._is_full():
                self._refused.append(passenger)
                passenger.state = PassengerState.REFUSED
            else:
                self._board(passenger)
                boards.append(passenger)
                effects.append(PassengerEvent("PICKUP", passenger, t, f))
        self._waiting = [p for p in self._waiting if p.src != f]
        self._exchange_end_ms = t + sum(p.boarding_ms for p in exits + boards)
        self._replan(t, None)
        self._phase = SimPhase.OPEN
        effects.append(StateReport(self._state(t, [f] + self._plan.queue())))
        effects.append(self._schedule(EventKind.CLOSE_START, self._exchange_end_ms))
        return effects

    def _closed(self, t: int) -> list[Effect]:
        """Refused passengers call again now (D8); then depart, or stay idle with the doors closed."""
        effects: list[Effect] = [RetryNeeded(p, t) for p in self._refused]
        self._refused = []
        if self._plan.is_empty():
            self._phase = SimPhase.IDLE
            effects.append(StateReport(self._state(t, [])))
            return effects
        return effects + self._depart(t)

    def _depart(self, t: int) -> list[Effect]:
        """Leave the current floor toward the first planned stop and report it (annex B "departure").

        The plan is recomputed from the moving state, exactly as the algorithm does when it receives
        the departure message, so that both compute the same queue."""
        self._phase = SimPhase.MOVING
        self._t0_ms = t
        self._target = self._plan.stops[0].floor
        self._replan(t, None)
        if self._plan.stops[0].floor != self._target:
            raise SimulationError(f"car {self._spec.id}: first stop changed at departure (bug guard)")
        effects: list[Effect] = [StateReport(self._state(t, self._plan.queue()))]
        arrival = t + self._table.travel_ms(abs(self._target - self._floor))
        effects.append(self._schedule(EventKind.ARRIVAL, arrival))
        return effects

    def _start_opening(self, now: int) -> list[Effect]:
        self._phase = SimPhase.OPENING
        return [self._schedule(EventKind.DOORS_OPENED, now + self._spec.door_open_ms)]

    # ----- helpers -----

    def _board(self, passenger: Passenger) -> None:
        if passenger in self._waiting:
            self._waiting.remove(passenger)
        self._riders.append(passenger)
        # A late boarder can have a smaller seq than someone already inside: keep seq order.
        self._riders.sort(key=lambda p: p.seq)
        passenger.state = PassengerState.RIDING
        if len(self._riders) > self._spec.capacity:
            raise SimulationError(f"car {self._spec.id} exceeds its capacity of {self._spec.capacity} (R48)")

    def _refuse(self, passenger: Passenger) -> list[Effect]:
        """Not planned; the retry is emitted when the doors have closed (departure, D8)."""
        passenger.state = PassengerState.REFUSED
        self._refused.append(passenger)
        return []

    def _is_full(self) -> bool:
        return len(self._riders) >= self._spec.capacity

    def _schedule(self, kind: EventKind, time_ms: int) -> ScheduleEvent:
        """Exactly one pending car event: a new one makes the previous one stale."""
        self._epoch += 1
        return ScheduleEvent(kind, time_ms, self._epoch)

    def _motion_state(self) -> MotionState:
        if self._phase is SimPhase.MOVING:
            return MotionState.moving_from(self._floor, self._t0_ms, self._target)
        return MotionState.stopped(self._floor)

    def _replan(self, now: int, newcomer: Passenger | None) -> None:
        """Same rules as the algorithm: anchor from the motion state, reference = own previous queue."""
        anchor = AnchorResolver.resolve(
            self._motion_state(),
            now,
            self._table,
            self._spec.floors,
            self._plan.queue(),
            newcomer.to_plan() if newcomer is not None else None,
        )
        self._plan = StopPlanner.plan(anchor, [p.to_plan() for p in self._riders], [p.to_plan() for p in self._waiting])

    def _state(self, t: int, queue: list[int]) -> ElevatorState:
        """State message with the optional sensors ``persons`` and ``load_kg`` (D15, D18)."""
        persons = self.persons()
        return ElevatorState(
            elevator_id=self._spec.id,
            time_ms=t,
            floor=self._floor,
            queue=tuple(queue),
            persons=persons,
            load_kg=float(PASSENGER_KG * persons),
        )

    def _position_and_speed(self, now: int) -> tuple[float, float]:
        """Float position (floors) and speed (floors/s) from annex A's motion profile, display only."""
        if self._phase is not SimPhase.MOVING:
            return float(self._floor), 0.0
        distance = abs(self._target - self._floor)
        v = self._spec.speed_milli / 1000.0
        a = self._spec.accel_milli / 1000.0
        e = max(0.0, (now - self._t0_ms) / 1000.0)
        if distance < v * v / a:
            # Triangular profile: top speed never reached.
            half = math.sqrt(distance / a)
            total = 2.0 * half
            top = a * half
            accel_time = half
        else:
            total = distance / v + v / a
            top = v
            accel_time = v / a
        e = min(e, total)
        if e < accel_time:
            covered, speed = 0.5 * a * e * e, a * e
        elif e <= total - accel_time:
            covered, speed = 0.5 * a * accel_time * accel_time + top * (e - accel_time), top
        else:
            remaining = total - e
            covered, speed = distance - 0.5 * a * remaining * remaining, a * remaining
        covered = min(max(covered, 0.0), float(distance))
        return self._floor + sign(self._target - self._floor) * covered, speed
