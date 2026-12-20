"""``requests.csv`` reader and writer (K§11, R57-R59, D8, D24, D25).

The reader rejects the whole file if any row is wrong, and lists every bad row with its line number
(D25: silently skipped rows would falsify the results).
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from elevator.domain.config import BuildingConfig
from elevator.domain.messages import RETRY_SUFFIX, Request
from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.csv_common import parse_int, parse_time_ms, read_rows, write_rows
from elevator.files.message_validator import MessageValidator
from elevator.timeutil import format_ms

REQUESTS_HEADER = ("request_id", "time_s", "src", "dst")


class RequestsCsvReader:
    """Reads and validates a requests file against a configuration."""

    def read(self, path: Path, config: BuildingConfig) -> list[Request]:
        """Return the requests in file order; raise ``InvalidInputError`` listing every bad row."""
        issues: list[ValidationIssue] = []
        requests: list[Request] = []
        seen_ids: set[str] = set()
        last_time_ms: int | None = None
        for line, cells in read_rows(path, REQUESTS_HEADER):
            where = f"line {line}"
            row_issues, time_ms, request = self._parse_row(where, cells, config, seen_ids)
            if time_ms is not None:
                # D24: equal times are fine (processed in file order), decreasing times are not (R59).
                if last_time_ms is not None and time_ms < last_time_ms:
                    row_issues.append(ValidationIssue(where, "time_s is earlier than the previous row (R59)"))
                last_time_ms = time_ms
            issues.extend(row_issues)
            if request is not None and not row_issues:
                requests.append(request)
        if issues:
            raise InvalidInputError(issues, source=str(path))
        return requests

    def _parse_row(
        self, where: str, cells: list[str], config: BuildingConfig, seen_ids: set[str]
    ) -> tuple[list[ValidationIssue], int | None, Request | None]:
        """Check one row: ``(issues, time_ms, request)``.

        ``time_ms`` is returned whenever the time cell is readable, even if another cell is wrong,
        so that the time order of the next row can still be checked. ``request`` is ``None`` as
        soon as one cell is wrong.
        """
        if len(cells) != len(REQUESTS_HEADER):
            return [ValidationIssue(where, f"expected {len(REQUESTS_HEADER)} cells, got {len(cells)}")], None, None
        request_id, time_text, src_text, dst_text = cells
        issues: list[ValidationIssue] = []

        if not request_id:
            issues.append(ValidationIssue(where, "request_id is empty"))
        elif request_id in seen_ids:
            issues.append(ValidationIssue(where, f"duplicate request_id '{request_id}'"))
        elif RETRY_SUFFIX.search(request_id):
            issues.append(ValidationIssue(where, f"request_id '{request_id}' uses the reserved '-retry<n>' suffix (D8)"))
        seen_ids.add(request_id)

        time_ms = parse_time_ms(time_text)
        if time_ms is None:
            issues.append(ValidationIssue(where, f"time_s '{time_text}' is not a decimal number >= 0"))
        src = parse_int(src_text)
        if src is None:
            issues.append(ValidationIssue(where, f"src '{src_text}' is not an integer"))
        dst = parse_int(dst_text)
        if dst is None:
            issues.append(ValidationIssue(where, f"dst '{dst_text}' is not an integer"))
        if src is not None and dst is not None:
            issues.extend(MessageValidator().trip(src, dst, config, where))

        if issues or time_ms is None or src is None or dst is None:
            return issues, time_ms, None
        return issues, time_ms, Request(request_id, time_ms, src, dst)


class RequestsCsvWriter:
    """Writes requests with exactly 3 decimals (D24): ``R1,3.100,0,7``."""

    def write(self, path: Path, requests: Sequence[Request]) -> None:
        rows = ([r.request_id, format_ms(r.time_ms), str(r.src), str(r.dst)] for r in requests)
        write_rows(path, REQUESTS_HEADER, rows)
