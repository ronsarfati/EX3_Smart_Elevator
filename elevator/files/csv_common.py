"""Helpers shared by ``requests_csv`` and ``output_csv``: strict cell parsing and file I/O (R57, D24).

Both files are UTF-8, comma-separated, with ``.`` as decimal point and an exact header line.
"""

from __future__ import annotations

import csv
import math
import re
from pathlib import Path
from typing import Iterable, Sequence

from elevator.errors import InvalidInputError, ValidationIssue
from elevator.timeutil import to_ms

# A time is a plain decimal number >= 0 ("3.10", "22.217"): this also refuses "nan", "inf", "-1", "1e3".
_TIME_PATTERN = re.compile(r"[0-9]+(\.[0-9]+)?")
# A floor is a plain integer, possibly negative (basements, K§2).
_INT_PATTERN = re.compile(r"-?[0-9]+")


def parse_time_ms(cell: str) -> int | None:
    """Seconds text -> milliseconds (D16), or ``None`` when the text is not a decimal number >= 0."""
    if not _TIME_PATTERN.fullmatch(cell):
        return None
    seconds = float(cell)
    # A digit string longer than ~308 digits overflows to ``inf``, which has no millisecond value.
    return to_ms(seconds) if math.isfinite(seconds) else None


def parse_int(cell: str) -> int | None:
    """Integer text -> ``int``, or ``None`` when the text is not an integer."""
    if not _INT_PATTERN.fullmatch(cell):
        return None
    try:
        return int(cell)
    except ValueError:
        # More than 4300 digits: Python's int/str conversion limit; such a cell is simply not a floor.
        return None


def read_rows(path: Path, header: Sequence[str]) -> list[tuple[int, list[str]]]:
    """Read a CSV file whose first line must be exactly ``header``.

    Returns ``(line_number, cells)`` for every data row, so that errors can name the line.
    Raises ``InvalidInputError`` if the file is not UTF-8, not readable as CSV (e.g. a cell larger
    than the ``csv`` field size limit) or the header is wrong.
    """
    source = str(path)
    expected = ",".join(header)
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            first = next(reader, None)
            if first is None:
                raise InvalidInputError([ValidationIssue("line 1", f"empty file, expected header '{expected}'")], source)
            if first != list(header):
                found = ",".join(first)
                raise InvalidInputError([ValidationIssue("line 1", f"header must be '{expected}', got '{found}'")], source)
            return [(reader.line_num, row) for row in reader]
    except UnicodeDecodeError as exc:
        raise InvalidInputError([ValidationIssue(source, f"not valid UTF-8: {exc}")]) from exc
    except csv.Error as exc:
        # ``reader`` exists here: ``open`` cannot raise ``csv.Error``. ``line_num`` is the line being read.
        raise InvalidInputError([ValidationIssue(f"line {reader.line_num}", f"unreadable CSV: {exc}")], source) from exc


def write_rows(path: Path, header: Sequence[str], rows: Iterable[Sequence[str]]) -> None:
    """Write a CSV file with ``\\n`` line endings, so the output is byte-identical on every OS."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
