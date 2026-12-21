"""Allocation on the ESP with a parallel PC copy and fallback (design 5.7, 6.2, D10, D25): a remote proxy.

``EspAllocator`` is an ``Allocator`` (so the simulator and the GUI use it unchanged) that:
- sends the configuration, every state report and every request to the ESP over HTTP (``HttpEspLink``);
- runs the same method locally on every call, so the PC model always stays up to date;
- follows the ESP's answer when it is a valid ``Response`` for the request, counting it as a mismatch
  when it differs from the PC's choice (a live equivalence check, D1, D10);
- on the first missing, late or invalid answer (after the link's timeout and retry), switches to
  ``pc_fallback`` for the rest of the run: the local copy answers instantly, the GUI shows a banner.
Link errors never escape: the run always completes. The reason is printed on stderr once.
"""

from __future__ import annotations

import dataclasses
import sys
from typing import TextIO

from elevator.core.allocators import Allocator, Decision, FleetAllocator
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import ElevatorState, Request
from elevator.errors import EspLinkError, InvalidResponseError, NotConfiguredError
from elevator.files.message_validator import MessageValidator
from elevator.remote.esp_link import HttpEspLink

MODE_ESP = "esp"
MODE_FALLBACK = "pc_fallback"


class EspAllocator(Allocator):
    """Remote allocator (the ESP decides) with a local ``FleetAllocator`` copy that takes over on failure."""

    def __init__(
        self,
        local: FleetAllocator,
        link: HttpEspLink,
        remote_method: str | None = None,
        log: TextIO | None = None,
    ) -> None:
        """``remote_method`` is the method sent to the ESP (default: the local one). Giving another one is a
        test and demo hook: the ESP then really disagrees with the PC, which shows the mismatch counter."""
        self._local = local
        self._link = link
        self._remote_method = remote_method or local.name
        self._log = log if log is not None else sys.stderr
        self._validator = MessageValidator()
        self._config: BuildingConfig | None = None
        self._reset_counters()

    # ----- read by the CLI and the GUI -----

    @property
    def name(self) -> str:  # type: ignore[override]  # the method is the local one, reported as usual
        return self._local.name

    @property
    def mode(self) -> str:
        """``esp`` while the ESP answers, ``pc_fallback`` after the first failure (until the next configure)."""
        return self._mode

    @property
    def fallback_reason(self) -> str | None:
        return self._fallback_reason

    @property
    def pending_request_id(self) -> str | None:
        """ID of the request the ESP is computing right now (read by the GUI thread: "waiting for the ESP")."""
        return self._pending_request_id

    # ----- Allocator -----

    def configure(self, config: BuildingConfig) -> None:
        self._local.configure(config)
        self._config = config
        self._reset_counters()
        try:
            self._link.post_config(config.raw, self._remote_method)
        except EspLinkError as exc:
            self._fall_back(f"configuration refused or not delivered: {exc}")

    def on_state(self, state: ElevatorState) -> None:
        self._local.on_state(state)
        if self._mode != MODE_ESP:
            return
        try:
            self._link.post_state(state)
        except EspLinkError as exc:
            # The ESP model would now miss a state report: its next answers could no longer be trusted.
            self._fall_back(f"state report not delivered: {exc}")

    def choose(self, request: Request) -> Decision:
        local = self._local.choose(request)
        if self._mode != MODE_ESP:
            return dataclasses.replace(local, source=MODE_FALLBACK)
        self._pending_request_id = request.request_id
        try:
            body, rtt_ms = self._link.post_request(request)
            elevator_id = self._checked_elevator(body, request)
        except EspLinkError as exc:
            self._fall_back(f"request {request.request_id}: {exc}")
            return dataclasses.replace(local, source=MODE_FALLBACK)
        finally:
            self._pending_request_id = None
        self._answers += 1
        self._rtts_ms.append(rtt_ms)
        if elevator_id != local.elevator_id:
            # D10: a valid answer is followed even when it differs; the difference is counted, not hidden.
            self._mismatches += 1
        # The costs shown stay the PC's evaluation (the ESP only returns a car, K§10).
        return dataclasses.replace(
            local, elevator_id=elevator_id, source=MODE_ESP, local_elevator_id=local.elevator_id, rtt_ms=rtt_ms
        )

    def commit(self, request: Request, elevator_id: str) -> None:
        # The ESP committed its own answer when it replied; only the PC copy still has to learn it.
        self._local.commit(request, elevator_id)

    def stats(self) -> dict:
        rtts = self._rtts_ms
        return {
            **self._local.stats(),
            "mode": self._mode,
            "answers": self._answers,
            "mismatches": self._mismatches,
            "rtt_ms_mean": round(sum(rtts) / len(rtts), 3) if rtts else None,
            "rtt_ms_max": round(max(rtts), 3) if rtts else None,
            "fallback_reason": self._fallback_reason,
        }

    # ----- internals -----

    def _checked_elevator(self, body: dict, request: Request) -> str:
        """The ESP's car if ``body`` is a valid ``Response`` for ``request`` (K§10, K§13.8), else an error."""
        if self._config is None:
            raise NotConfiguredError("EspAllocator used before configure()")
        issues = self._validator.response(body, request, self._config)
        if issues:
            raise InvalidResponseError("invalid answer: " + "; ".join(str(issue) for issue in issues))
        return str(body["elevator_id"])

    def _fall_back(self, reason: str) -> None:
        if self._mode == MODE_FALLBACK:
            return
        self._mode = MODE_FALLBACK
        self._fallback_reason = reason
        print(f"ESP link lost ({reason}); the PC allocator takes over until the end of the run (D10)",
              file=self._log, flush=True)

    def _reset_counters(self) -> None:
        self._mode = MODE_ESP
        self._fallback_reason: str | None = None
        self._pending_request_id: str | None = None
        self._answers = 0
        self._mismatches = 0
        self._rtts_ms: list[float] = []
