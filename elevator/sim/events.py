"""Queued events and their exact order (design 2.10, D23).

At equal times: car events first (cars in configuration order), then retries, then new requests
(in file order, live requests after file ones); otherwise first in, first out. This total order
makes every run reproducible.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from enum import Enum

from elevator.sim.passenger import Passenger


class EventKind(Enum):
    ARRIVAL = "ARRIVAL"  # a moving car reaches its target floor
    DOORS_OPENED = "DOORS_OPENED"  # doors fully open: exits, then entries
    CLOSE_START = "CLOSE_START"  # exchange finished: doors start closing
    CLOSED = "CLOSED"  # doors closed: depart or become idle
    RETRY = "RETRY"  # a refused passenger calls again (D8)
    REQUEST = "REQUEST"  # a passenger calls for the first time

    @property
    def priority_class(self) -> int:
        """0 = car event, 1 = retry, 2 = new request (design 2.10)."""
        if self is EventKind.RETRY:
            return 1
        if self is EventKind.REQUEST:
            return 2
        return 0


@dataclass(frozen=True, slots=True)
class Event:
    """One queued event. ``car_index`` and ``epoch`` matter for car events; ``passenger`` for retries
    and requests; ``request_index`` (file order, live requests after) only for requests."""

    time_ms: int
    kind: EventKind
    car_index: int = 0
    epoch: int = 0
    passenger: Passenger | None = None
    request_index: int = 0

    def sub_key(self) -> int:
        """Second tie-breaker: car index for car events, request index for requests, 0 for retries."""
        if self.kind is EventKind.REQUEST:
            return self.request_index
        if self.kind is EventKind.RETRY:
            return 0
        return self.car_index


class EventQueue:
    """Priority queue on ``heapq`` with key ``(time_ms, class, sub, seq)``; ``seq`` keeps it stable."""

    def __init__(self) -> None:
        self._heap: list[tuple[tuple[int, int, int, int], Event]] = []
        self._seq = 0  # insertion counter: FIFO among otherwise equal keys

    def push(self, event: Event) -> None:
        key = (event.time_ms, event.kind.priority_class, event.sub_key(), self._seq)
        self._seq += 1
        # The key is unique (seq), so heapq never has to compare two Event objects.
        heapq.heappush(self._heap, (key, event))

    def pop(self) -> Event:
        """Remove and return the first event (``IndexError`` when empty)."""
        return heapq.heappop(self._heap)[1]

    def peek_time(self) -> int | None:
        """Time of the first event, or ``None`` when the queue is empty."""
        return self._heap[0][0][0] if self._heap else None

    def __len__(self) -> int:
        return len(self._heap)
