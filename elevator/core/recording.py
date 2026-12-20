"""Decorator that records every allocator call in a ``messages.jsonl`` file (design 7.4, D30).

The recorded sequence is later replayed on the C++ core and on the board to prove that they take
exactly the same decisions as Python (D1).
"""

from __future__ import annotations

from elevator.core.allocators import Allocator, Decision
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import ElevatorState, Request
from elevator.errors import ElevatorError
from elevator.files.message_log import MessageLog


class RecordingAllocator(Allocator):
    """Wraps any ``Allocator``; each call is delegated first, then written (errors propagate unrecorded)."""

    def __init__(self, inner: Allocator, log: MessageLog, method: str) -> None:
        self._inner = inner
        self._log = log
        self._method = method
        self._pending: Decision | None = None  # decision of the last ``choose``, written at ``commit``

    @property
    def name(self) -> str:  # type: ignore[override]  # delegated instead of a class attribute
        return self._inner.name

    def configure(self, config: BuildingConfig) -> None:
        self._inner.configure(config)
        self._pending = None
        self._log.write_config(self._method, config.raw)

    def on_state(self, state: ElevatorState) -> None:
        self._inner.on_state(state)
        self._log.write_state(state)

    def choose(self, request: Request) -> Decision:
        decision = self._inner.choose(request)
        self._pending = decision
        return decision

    def commit(self, request: Request, elevator_id: str) -> None:
        decision = self._pending
        if decision is None or decision.request_id != request.request_id:
            raise ElevatorError(f"commit of request {request.request_id} without a matching choose")
        self._inner.commit(request, elevator_id)
        self._pending = None
        self._log.write_request(request, elevator_id, decision)

    def stats(self) -> dict:
        return self._inner.stats()
