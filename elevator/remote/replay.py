"""Replay a recorded message sequence on two allocation cores and compare them (design 6.4, 7.1, D1, D30).

A sequence is the content of a ``messages.jsonl`` file written by ``RecordingAllocator`` (design 7.4).
``SequenceReplayer`` sends every line to a *reference* and a *candidate* ``CoreDriver`` and compares,
with plain equality of integers, strings and booleans: the motion tables after the configuration, every
decision (chosen car, overflow, and for every car its cost, distance, arrival and planned queue) and the
snapshot of every car model after every line. It stops at the first difference and says where it is.

``BoardDriver`` drives the real ESP32 (or the fake ESP) over the HTTP API of design 7.2 (task T21).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence

from elevator.core.allocators import FleetAllocator, make_allocator
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import ElevatorState, Request
from elevator.errors import (
    CppCoreError,
    InvalidInputError,
    InvalidResponseError,
    NotConfiguredError,
    ValidationIssue,
)
from elevator.files.config_validator import ConfigValidator
from elevator.files.message_validator import MessageValidator
from elevator.remote.cpp_process import CppCoreProcess
from elevator.remote.esp_link import HttpEspLink


class CoreDriver(Protocol):
    """One target of a replay (design 5.7). Errors are ``ElevatorError``s."""

    def configure(self, method: str, raw_config: dict) -> None:
        """Reset the core with a configuration and a method name."""

    def state(self, state: dict) -> None:
        """Apply one contract ``ElevatorState``."""

    def decide(self, request: dict, committed: str) -> dict:
        """``choose`` for one contract ``Request`` (decision wire returned), then ``commit`` of ``committed``."""

    def snapshot(self) -> list[dict] | None:
        """Every car model as ``CAR_SNAPSHOT`` dicts, or ``None`` if the target cannot report it."""

    def tables(self) -> list[dict] | None:
        """Every car's motion tables, or ``None`` if the target cannot report them."""


class PythonCoreDriver:
    """The Python core (``make_allocator``), with the same validation as the C++ codec (D25)."""

    def __init__(self) -> None:
        self._config: BuildingConfig | None = None
        self._allocator: FleetAllocator | None = None

    def configure(self, method: str, raw_config: dict) -> None:
        config = ConfigValidator().build(raw_config)
        allocator = make_allocator(method)
        allocator.configure(config)
        self._config, self._allocator = config, allocator

    def state(self, state: dict) -> None:
        config, allocator = self._configured()
        self._raise_if_invalid(MessageValidator().state(state, config))
        allocator.on_state(ElevatorState.from_wire(state))

    def decide(self, request: dict, committed: str) -> dict:
        config, allocator = self._configured()
        self._raise_if_invalid(MessageValidator().request(request, config))
        message = Request.from_wire(request)
        decision = allocator.choose(message)
        allocator.commit(message, committed)
        return decision.to_wire()

    def snapshot(self) -> list[dict] | None:
        return self._configured()[1].fleet.snapshot()

    def tables(self) -> list[dict] | None:
        return self._configured()[1].fleet.tables()

    def _configured(self) -> tuple[BuildingConfig, FleetAllocator]:
        if self._config is None or self._allocator is None:
            raise NotConfiguredError("PythonCoreDriver used before configure()")
        return self._config, self._allocator

    @staticmethod
    def _raise_if_invalid(issues: list[ValidationIssue]) -> None:
        if issues:
            raise InvalidInputError(issues)


class CppCoreDriver:
    """The C++ core through the ``alloc_cli`` commands of design 7.1."""

    def __init__(self, process: CppCoreProcess) -> None:
        self._process = process

    def configure(self, method: str, raw_config: dict) -> None:
        self._call({"cmd": "config", "method": method, "config": raw_config})

    def state(self, state: dict) -> None:
        self._call({"cmd": "state", "state": state})

    def decide(self, request: dict, committed: str) -> dict:
        decision = self._call({"cmd": "choose", "request": request})["decision"]
        self._call({"cmd": "commit", "request": request, "elevator_id": committed})
        return decision

    def snapshot(self) -> list[dict] | None:
        return self._call({"cmd": "snapshot"})["cars"]

    def tables(self) -> list[dict] | None:
        return self._call({"cmd": "tables"})["cars"]

    def _call(self, command: dict[str, Any]) -> dict[str, Any]:
        """One command; a refused command becomes a ``CppCoreError`` with the C++ messages."""
        reply = self._process.call(command)
        if reply.get("ok") is not True:
            messages = reply.get("errors") or [reply.get("error", "no error message")]
            raise CppCoreError(f"alloc_cli refused '{command['cmd']}': " + "; ".join(str(m) for m in messages))
        return reply


class BoardDriver:
    """The board (or the fake ESP) through its HTTP API (design 7.2); errors are ``EspLinkError``s.

    The API has no ``choose``/``commit`` split: ``POST /request`` chooses *and* commits the board's own
    choice, and the full decision is read back from ``GET /status`` (``last_decision``). So the board
    cannot be told which car to commit; with a sequence recorded by the same method, ``committed`` is the
    reference's choice, and any other choice by the board shows up as a decision difference anyway.
    The board does not expose its car models: ``snapshot`` and ``tables`` return ``None`` (not compared).
    """

    def __init__(self, link: HttpEspLink) -> None:
        self._link = link
        self._round_trips_ms: list[float] = []

    @property
    def round_trips_ms(self) -> list[float]:
        """Round trip of every ``POST /request`` so far, in ms (reported by the board test)."""
        return list(self._round_trips_ms)

    def configure(self, method: str, raw_config: dict) -> None:
        self._link.post_config(raw_config, method)

    def state(self, state: dict) -> None:
        self._link.post_state(ElevatorState.from_wire(state))

    def decide(self, request: dict, committed: str) -> dict:
        reply, round_trip_ms = self._link.post_request(Request.from_wire(request))
        self._round_trips_ms.append(round_trip_ms)
        decision = self._link.get_status().get("last_decision")
        # The reply and the status must describe the same decision, or the comparison would be meaningless.
        if not isinstance(decision, dict) or decision.get("request_id") != request.get("request_id"):
            raise InvalidResponseError(f"GET /status: last_decision {decision!r} is not for {request.get('request_id')}")
        if reply.get("elevator_id") != decision.get("elevator_id"):
            raise InvalidResponseError(f"POST /request answered {reply!r} but last_decision chose {decision!r}")
        return decision

    def snapshot(self) -> list[dict] | None:
        return None

    def tables(self) -> list[dict] | None:
        return None


@dataclass(frozen=True, slots=True)
class ReplayReport:
    """Result of a replay. ``steps`` = lines replayed; ``decisions`` = decisions compared."""

    ok: bool
    steps: int
    decisions: int
    first_difference: str | None


def first_difference(reference: object, candidate: object, path: str = "") -> str | None:
    """Path and both values of the first difference between two JSON-like values, or ``None``.

    Stricter than ``==``: in Python ``True == 1`` and ``1 == 1.0``, but a bool, an int and a float are
    different JSON values, so the types are compared too (integers only, D16).
    """
    where = path or "(root)"
    if type(reference) is not type(candidate):
        return f"{where}: reference={reference!r} candidate={candidate!r} (types differ)"
    if isinstance(reference, dict):
        assert isinstance(candidate, dict)
        if set(reference) != set(candidate):  # key order does not matter in JSON objects
            return f"{where}: keys reference={sorted(reference)} candidate={sorted(candidate)}"
        for key in reference:
            found = first_difference(reference[key], candidate[key], f"{path}.{key}" if path else key)
            if found is not None:
                return found
        return None
    if isinstance(reference, list):
        assert isinstance(candidate, list)
        if len(reference) != len(candidate):
            return f"{where}: lengths differ, reference={reference!r} candidate={candidate!r}"
        for index, (left, right) in enumerate(zip(reference, candidate)):
            found = first_difference(left, right, f"{path}[{index}]")
            if found is not None:
                return found
        return None
    if reference != candidate:
        return f"{where}: reference={reference!r} candidate={candidate!r}"
    return None


class SequenceReplayer:
    """Replays the lines of a message log on two drivers and compares them after every line (design 7.1)."""

    def __init__(self, reference: CoreDriver, candidate: CoreDriver) -> None:
        self._reference = reference
        self._candidate = candidate

    def replay(self, lines: Sequence[dict]) -> ReplayReport:
        """Replay ``lines`` (``MessageLog.read`` output); the first line must be the ``config`` line."""
        if not lines or lines[0].get("type") != "config":
            raise InvalidInputError([ValidationIssue("line 1", "a message log must start with a config line")])
        first = lines[0]
        for driver in (self._reference, self._candidate):
            driver.configure(first["method"], first["config"])
        difference = self._compare("line 1 (config) tables", self._reference.tables(), self._candidate.tables())
        if difference is not None:
            return ReplayReport(False, 1, 0, difference)

        decisions = 0
        for number, line in enumerate(lines[1:], start=2):
            kind = line.get("type")
            if kind == "state":
                self._reference.state(line["state"])
                self._candidate.state(line["state"])
            elif kind == "request":
                expected = self._reference.decide(line["request"], line["committed"])
                actual = self._candidate.decide(line["request"], line["committed"])
                decisions += 1
                difference = self._compare(f"line {number} (request) decision", expected, actual)
                if difference is not None:
                    return ReplayReport(False, number, decisions, difference)
            else:
                raise InvalidInputError([ValidationIssue(f"line {number}", f"unexpected line type {kind!r}")])
            difference = self._compare(
                f"line {number} ({kind}) snapshot", self._reference.snapshot(), self._candidate.snapshot()
            )
            if difference is not None:
                return ReplayReport(False, number, decisions, difference)
        return ReplayReport(True, len(lines), decisions, None)

    @staticmethod
    def _compare(context: str, reference: object, candidate: object) -> str | None:
        """``None`` when equal, or when one side cannot report this value (``None``, e.g. the board)."""
        if reference is None or candidate is None:
            return None
        found = first_difference(reference, candidate)
        return None if found is None else f"{context}: {found}"
