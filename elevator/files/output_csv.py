"""``output.csv`` rows, writer and reader (K§12, R60-R62, D24).

The reader accepts any contract output file (ours or another group's), so the metrics of design
2.14 can be computed on it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.csv_common import parse_int, parse_time_ms, read_rows, write_rows
from elevator.timeutil import format_ms

OUTPUT_HEADER = ("request_id", "time_s", "src", "dst", "elevator_id", "event", "floor")
EVENTS = ("ASSIGN", "PICKUP", "DROPOFF")


@dataclass(frozen=True, slots=True)
class OutputRow:
    """One passenger event: the request columns plus the car, the event and the floor (R21)."""

    request_id: str
    time_ms: int
    src: int
    dst: int
    elevator_id: str
    event: str
    floor: int

    def __post_init__(self) -> None:
        if self.event not in EVENTS:
            raise ValueError(f"event must be one of {EVENTS}, got {self.event!r}")

    def to_cells(self) -> list[str]:
        """CSV cells, time with exactly 3 decimals (D24)."""
        return [
            self.request_id,
            format_ms(self.time_ms),
            str(self.src),
            str(self.dst),
            self.elevator_id,
            self.event,
            str(self.floor),
        ]


class OutputCsvWriter:
    """Writes rows as given: the simulator already orders them by time, then occurrence (D24)."""

    def write(self, path: Path, rows: Sequence[OutputRow]) -> None:
        write_rows(path, OUTPUT_HEADER, (row.to_cells() for row in rows))


class OutputCsvReader:
    """Reads an output file; raises ``InvalidInputError`` listing every bad row."""

    def read(self, path: Path) -> list[OutputRow]:
        issues: list[ValidationIssue] = []
        rows: list[OutputRow] = []
        for line, cells in read_rows(path, OUTPUT_HEADER):
            row_issues, row = self._parse_row(f"line {line}", cells)
            issues.extend(row_issues)
            if row is not None:
                rows.append(row)
        if issues:
            raise InvalidInputError(issues, source=str(path))
        return rows

    def _parse_row(self, where: str, cells: list[str]) -> tuple[list[ValidationIssue], OutputRow | None]:
        if len(cells) != len(OUTPUT_HEADER):
            return [ValidationIssue(where, f"expected {len(OUTPUT_HEADER)} cells, got {len(cells)}")], None
        request_id, time_text, src_text, dst_text, elevator_id, event, floor_text = cells
        issues: list[ValidationIssue] = []
        if not request_id:
            issues.append(ValidationIssue(where, "request_id is empty"))
        if not elevator_id:
            issues.append(ValidationIssue(where, "elevator_id is empty"))
        if event not in EVENTS:
            issues.append(ValidationIssue(where, f"event must be one of {', '.join(EVENTS)}, got '{event}'"))
        time_ms = parse_time_ms(time_text)
        if time_ms is None:
            issues.append(ValidationIssue(where, f"time_s '{time_text}' is not a decimal number >= 0"))
        src, dst, floor = parse_int(src_text), parse_int(dst_text), parse_int(floor_text)
        for name, text, value in (("src", src_text, src), ("dst", dst_text, dst), ("floor", floor_text, floor)):
            if value is None:
                issues.append(ValidationIssue(where, f"{name} '{text}' is not an integer"))
        if issues or time_ms is None or src is None or dst is None or floor is None:
            return issues, None
        return [], OutputRow(request_id, time_ms, src, dst, elevator_id, event, floor)
