"""Event-driven simulation engine (design 2.10, 2.11, D8, D10, D23).

The engine owns the clock, the event queue, the passengers and the output rows. It talks to the
allocation algorithm only through the ``Allocator`` interface (dependency inversion), so the local
methods, the recording decorator and the ESP client are interchangeable. Decisions take 0 s of
simulated time (D10) and the engine never reads a real clock (D23).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from elevator.core.allocators import Allocator, Decision
from elevator.core.motion import MotionTable
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import Request
from elevator.errors import InvalidInputError, SimulationError, UnknownElevatorError, ValidationIssue
from elevator.files.output_csv import OutputRow
from elevator.sim.boarding import BoardingSampler
from elevator.sim.car import CarView, SimCar
from elevator.sim.effects import Effect, PassengerEvent, RetryNeeded, ScheduleEvent, StateReport
from elevator.sim.events import Event, EventKind, EventQueue
from elevator.sim.metrics import MetricsCalculator, RunMetrics
from elevator.sim.passenger import Passenger, PassengerState

# Number of latest output rows kept in a snapshot (GUI event list).
RECENT_ROWS = 20


@dataclass(frozen=True, slots=True)
class EngineSnapshot:
    """Read model of the running simulation (GUI)."""

    now_ms: int
    cars: tuple[CarView, ...]
    waiting: tuple[Passenger, ...]
    delivered: int
    last_decision: Decision | None
    recent_rows: tuple[OutputRow, ...]


@dataclass(frozen=True, slots=True)
class RunResult:
    """Result of a complete run (CLI ``run``, experiments)."""

    rows: tuple[OutputRow, ...]
    metrics: RunMetrics
    allocator_stats: dict
    state_messages: int


class SimulationEngine:
    """One building, one allocator, one run."""

    def __init__(self, config: BuildingConfig, allocator: Allocator) -> None:
        self._config = config
        self._allocator = allocator
        allocator.configure(config)
        self._cars = tuple(
            SimCar(spec, MotionTable(spec.speed_milli, spec.accel_milli, spec.floors.span()), index)
            for index, spec in enumerate(config.elevators)
        )
        self._queue = EventQueue()
        self._sampler = BoardingSampler(config.seed)
        self._passengers: list[Passenger] = []
        self._ids: set[str] = set()
        self._rows: list[OutputRow] = []
        self._now_ms = 0
        self._next_seq = 0  # global assignment order, the same counter as the allocator's model
        self._next_request_index = 0  # file order, then live requests (design 2.10)
        self._state_messages = 0
        self._last_decision: Decision | None = None

    # ----- read-only properties -----

    @property
    def config(self) -> BuildingConfig:
        """The building being simulated (read by the GUI to validate live entries)."""
        return self._config

    @property
    def now_ms(self) -> int:
        return self._now_ms

    @property
    def rows(self) -> tuple[OutputRow, ...]:
        return tuple(self._rows)

    @property
    def cars(self) -> tuple[SimCar, ...]:
        return self._cars

    @property
    def passengers(self) -> tuple[Passenger, ...]:
        return tuple(self._passengers)

    @property
    def state_messages(self) -> int:
        return self._state_messages

    # ----- inputs -----

    def load_requests(self, requests: Sequence[Request]) -> None:
        """Queue the requests of a file; one boarding draw ``z`` per passenger, in file order (D20)."""
        for request in requests:
            self._enqueue(request)

    def add_request(self, request: Request) -> None:
        """A live request (GUI): it cannot be in the past, and its ID must be new."""
        issues: list[ValidationIssue] = []
        if request.time_ms < self._now_ms:
            issues.append(ValidationIssue("time_s", f"request time is before the simulation time {self._now_ms} ms"))
        if request.request_id in self._ids:
            issues.append(ValidationIssue("request_id", f"duplicate request_id '{request.request_id}'"))
        if not self._config.servable(request.src, request.dst):
            issues.append(ValidationIssue("dst", f"no elevator serves both floors {request.src} and {request.dst}"))
        if issues:
            raise InvalidInputError(issues)
        self._enqueue(request)

    def hold_door(self, elevator_id: str) -> str:
        """D9 "door blocked" button: keeps the doors open 5 s longer, only while they are open."""
        car = self._cars[self._config.index_of(elevator_id)]
        effects = car.hold_door(self._now_ms)
        if not effects:
            return f"{elevator_id}: doors are not open ({car.phase.value}); nothing done"
        self._apply(car, effects)
        return f"{elevator_id}: doors held open 5 s longer"

    # ----- running -----

    def run_until(self, time_ms: int) -> None:
        """Process every event up to ``time_ms`` included, then set the clock to ``time_ms``."""
        while (next_time := self._queue.peek_time()) is not None and next_time <= time_ms:
            self._step()
        self._now_ms = max(self._now_ms, time_ms)

    def run_to_completion(self) -> RunResult:
        """Run until the queue is empty; every passenger must then be delivered."""
        while self._queue:
            self._step()
        undelivered = [p.passenger_id for p in self._passengers if p.state is not PassengerState.DELIVERED]
        if undelivered:
            raise SimulationError(f"run ended with undelivered passengers: {undelivered}")
        return RunResult(
            rows=tuple(self._rows),
            metrics=MetricsCalculator.compute(self._rows),
            allocator_stats=self._allocator.stats(),
            state_messages=self._state_messages,
        )

    def snapshot(self) -> EngineSnapshot:
        called = [p for p in self._passengers if p.first_assign_ms is not None]
        return EngineSnapshot(
            now_ms=self._now_ms,
            cars=tuple(car.view(self._now_ms) for car in self._cars),
            waiting=tuple(p for p in called if p.state in (PassengerState.WAITING, PassengerState.REFUSED)),
            delivered=sum(1 for p in called if p.state is PassengerState.DELIVERED),
            last_decision=self._last_decision,
            recent_rows=tuple(self._rows[-RECENT_ROWS:]),
        )

    # ----- private -----

    def _enqueue(self, request: Request) -> None:
        passenger = Passenger(passenger_id=request.request_id, src=request.src, dst=request.dst, z=self._sampler.next_z())
        self._passengers.append(passenger)
        self._ids.add(request.request_id)
        self._queue.push(Event(request.time_ms, EventKind.REQUEST, passenger=passenger, request_index=self._next_request_index))
        self._next_request_index += 1

    def _step(self) -> None:
        event = self._queue.pop()
        self._now_ms = event.time_ms
        if event.kind is EventKind.REQUEST:
            self._handle_request(event.passenger.current_request(event.time_ms), event.passenger)
        elif event.kind is EventKind.RETRY:
            self._handle_request(event.passenger.start_retry(event.time_ms), event.passenger)
        else:
            car = self._cars[event.car_index]
            self._apply(car, car.handle(event))

    def _handle_request(self, request: Request, passenger: Passenger) -> None:
        """Design 2.10: choose, check, ASSIGN row, commit, give the passenger to the car, apply effects."""
        decision = self._allocator.choose(request)
        car = self._checked_car(decision, request)
        self._last_decision = decision
        self._rows.append(OutputRow(request.request_id, request.time_ms, request.src, request.dst, car.spec.id, "ASSIGN", request.src))
        self._allocator.commit(request, car.spec.id)
        boarding_ms = BoardingSampler.boarding_ms(car.spec.boarding, passenger.z)
        passenger.assign(car.spec.id, self._next_seq, boarding_ms, request.time_ms)
        self._next_seq += 1
        self._apply(car, car.assign(passenger, request.time_ms))

    def _checked_car(self, decision: Decision, request: Request) -> SimCar:
        """R71: the chosen car must exist and serve both floors, otherwise the decision is a bug."""
        try:
            car = self._cars[self._config.index_of(decision.elevator_id)]
        except UnknownElevatorError as exc:
            raise SimulationError(f"request {request.request_id}: {exc}") from exc
        if not car.spec.serves(request.src, request.dst):
            raise SimulationError(
                f"request {request.request_id}: elevator {car.spec.id} does not serve floors {request.src} and {request.dst}"
            )
        return car

    def _apply(self, car: SimCar, effects: list[Effect]) -> None:
        """Apply a car's effects in emission order (design 2.10)."""
        for effect in effects:
            if isinstance(effect, PassengerEvent):
                p = effect.passenger
                self._rows.append(OutputRow(p.request_id, effect.time_ms, p.src, p.dst, car.spec.id, effect.event, effect.floor))
            elif isinstance(effect, ScheduleEvent):
                self._queue.push(Event(effect.time_ms, effect.kind, car_index=car.index, epoch=effect.epoch))
            elif isinstance(effect, StateReport):
                self._state_messages += 1
                self._allocator.on_state(effect.state)
            elif isinstance(effect, RetryNeeded):
                self._queue.push(Event(effect.time_ms, EventKind.RETRY, car_index=car.index, passenger=effect.passenger))
