"""``messages.jsonl``: the recorded sequence of allocator calls (design 7.4, D30).

One JSON object per line, in call order:
``{"type":"config","method":M,"config":{...}}``, then ``{"type":"state","state":{...}}`` and
``{"type":"request","request":{...},"committed":"E1","decision":DECISION}``.
The equivalence test replays these lines on Python and on the C++ core (D1).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import IO, Protocol

from elevator.domain.messages import ElevatorState, Request
from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.strict_json import loads_strict

LINE_TYPES = ("config", "state", "request")


class WireObject(Protocol):
    """Anything that serializes itself to a contract-style dict (e.g. ``Decision``, task T9)."""

    def to_wire(self) -> dict: ...


class MessageLog:
    """Writer (``open_for_write`` ... ``close``) and reader (``read``) of a message log."""

    def __init__(self, handle: IO[str]) -> None:
        self._handle = handle

    @classmethod
    def open_for_write(cls, path: Path) -> MessageLog:
        return cls(path.open("w", encoding="utf-8", newline="\n"))

    def write_config(self, method: str, raw_config: dict) -> None:
        self._write({"type": "config", "method": method, "config": raw_config})

    def write_state(self, state: ElevatorState) -> None:
        self._write({"type": "state", "state": state.to_wire()})

    def write_request(self, request: Request, committed: str, decision: WireObject) -> None:
        self._write({"type": "request", "request": request.to_wire(), "committed": committed, "decision": decision.to_wire()})

    def close(self) -> None:
        self._handle.close()

    def __enter__(self) -> MessageLog:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _write(self, line: dict) -> None:
        # Compact separators: one short line per call; the order of keys is kept as written.
        self._handle.write(json.dumps(line, separators=(",", ":")) + "\n")

    @staticmethod
    def read(path: Path) -> list[dict]:
        """Parse every non-empty line strictly; each must be an object with a known ``type``."""
        lines: list[dict] = []
        issues: list[ValidationIssue] = []
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not text.strip():
                continue
            value = loads_strict(text, f"{path}:{number}")
            if not isinstance(value, dict) or value.get("type") not in LINE_TYPES:
                issues.append(ValidationIssue(f"line {number}", f"expected an object with type in {LINE_TYPES}"))
            else:
                lines.append(value)
        if issues:
            raise InvalidInputError(issues, source=str(path))
        return lines
