"""One simulated person, followed across retries (design 4.3, 5.5, 2.11, D8).

A passenger keeps the same ``passenger_id`` (the ID of the input file) for the whole run, while its
``request_id`` changes when a full car refuses it: ``R5``, then ``R5-retry1``, ``R5-retry2``...
Its total time is always counted from the *first* ``ASSIGN`` (R4, D8).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from elevator.core.planner import PlanPassenger
from elevator.domain.messages import Request
from elevator.errors import SimulationError

# Design 2.11, D8 refinement (21/12/2026): saturation never stops a run, refusals are only counted and reported.
# This guard exists for genuine bugs (a refusal loop that can never end); real saturated runs stay far below it.
RETRY_BUG_GUARD = 10_000


class PassengerState(Enum):
    """Where the passenger is in its trip."""

    WAITING = "WAITING"  # not yet called, or assigned and waiting at ``src``
    RIDING = "RIDING"  # inside the car
    REFUSED = "REFUSED"  # a full car could not take it; a retry request will follow (D8)
    DELIVERED = "DELIVERED"  # left the car at ``dst``


# eq=False: two passengers are equal only if they are the same object (identity), which is what the
# simulator needs when it moves people between lists.
@dataclass(eq=False)
class Passenger:
    """Mutable record of one person; only the simulator changes it."""

    passenger_id: str
    src: int
    dst: int
    z: float  # standard normal draw of D20, kept for the whole run (also after a retry)
    request_id: str = ""
    first_assign_ms: int | None = None
    elevator_id: str | None = None
    seq: int = -1  # global assignment order of the current request (same counter as the allocator)
    retries: int = 0
    boarding_ms: int = 0  # boarding (and exit) time in the current car, design 2.12
    state: PassengerState = PassengerState.WAITING

    def __post_init__(self) -> None:
        if self.src == self.dst:
            raise ValueError(f"passenger {self.passenger_id}: src and dst must differ")
        if not self.request_id:
            self.request_id = self.passenger_id

    def current_request(self, time_ms: int) -> Request:
        """The request of the current ID, called at ``time_ms``."""
        return Request(request_id=self.request_id, time_ms=time_ms, src=self.src, dst=self.dst)

    def start_retry(self, time_ms: int) -> Request:
        """New request after a refusal: ``<passenger_id>-retry<n>``, never nested (D8, design 2.11)."""
        if self.retries >= RETRY_BUG_GUARD:
            raise SimulationError(
                f"passenger {self.passenger_id} refused more than {RETRY_BUG_GUARD} times: this indicates a "
                "simulator bug (endless refusal loop), not normal saturation"
            )
        self.retries += 1
        self.request_id = f"{self.passenger_id}-retry{self.retries}"
        self.state = PassengerState.WAITING
        self.elevator_id = None
        return self.current_request(time_ms)

    def assign(self, elevator_id: str, seq: int, boarding_ms: int, time_ms: int) -> None:
        """Record the car chosen for the current request; the first assignment time is kept forever."""
        if self.first_assign_ms is None:
            self.first_assign_ms = time_ms
        self.elevator_id = elevator_id
        self.seq = seq
        self.boarding_ms = boarding_ms
        self.state = PassengerState.WAITING

    def to_plan(self) -> PlanPassenger:
        """The passenger as the stop planner sees it (same ``pid`` as the allocator's model)."""
        return PlanPassenger(pid=self.request_id, src=self.src, dst=self.dst, seq=self.seq)
