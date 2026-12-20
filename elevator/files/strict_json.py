"""Strict JSON parsing and the shared JSON type rules of D25.

``loads_strict`` refuses what Python's ``json`` module silently accepts: duplicate keys (the last one
would win), ``NaN``, ``Infinity`` and numbers too large for a double. ``JsonChecker`` applies the
schema-like rules (required keys, no extra key, types, minimums) to parsed values and collects
*every* problem instead of stopping at the first one, so a file is reported in full (D25).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Sequence

from elevator.errors import InvalidInputError, ValidationIssue

ROOT_PATH = "(root)"


class _StrictJsonError(ValueError):
    """Raised by the parser hooks; turned into an ``InvalidInputError`` by ``loads_strict``."""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise _StrictJsonError(f"duplicate key '{key}'")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise _StrictJsonError(f"'{name}' is not a valid JSON number")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise _StrictJsonError(f"number {text} is too large")
    return value


def read_utf8(path: Path) -> str:
    """Read a whole text file as UTF-8; bytes that are not UTF-8 are invalid input (R57, D25), not a crash."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidInputError([ValidationIssue(str(path), f"not valid UTF-8: {exc}")]) from exc


def loads_strict(text: str, source: str) -> object:
    """Parse JSON ``text``; ``source`` names the file or message in the error."""
    try:
        return json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except _StrictJsonError as exc:
        raise InvalidInputError([ValidationIssue(source, str(exc))]) from exc
    except json.JSONDecodeError as exc:
        message = f"invalid JSON at line {exc.lineno} column {exc.colno}: {exc.msg}"
        raise InvalidInputError([ValidationIssue(source, message)]) from exc
    except ValueError as exc:
        # Must come after the two ValueError subclasses above. Python refuses to convert an integer
        # of more than 4300 digits (int/str conversion limit): the input is wrong, not our program.
        raise InvalidInputError([ValidationIssue(source, f"invalid number: {exc}")]) from exc


def is_number(value: object) -> bool:
    """A finite JSON number; ``true``/``false`` are never numbers (D25).

    A Python ``int`` is always finite, so ``math.isfinite`` is only called on floats: on a huge
    ``int`` (e.g. 10**400) it would raise ``OverflowError`` instead of answering.
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def is_integer(value: object) -> bool:
    """A JSON number with a zero fraction: ``3`` and ``3.0`` are integers (JSON Schema 2020-12)."""
    return is_number(value) and (isinstance(value, int) or float(value).is_integer())


def join_path(parent: str, key: str) -> str:
    """``("building", "name") -> "building.name"``; top-level keys have no prefix."""
    return f"{parent}.{key}" if parent else key


class JsonChecker:
    """Collects ``ValidationIssue``s while checking parsed JSON against schema-like rules.

    Field checks take ``(obj, key, parent_path)``: a missing key returns ``None`` silently (it was
    already reported by ``object``); a wrong value adds an issue and returns ``None``; a valid value
    is returned converted (``3.0`` -> ``3`` for integers) so that later rules can use it.
    """

    def __init__(self) -> None:
        self.issues: list[ValidationIssue] = []

    def add(self, path: str, message: str) -> None:
        self.issues.append(ValidationIssue(path or ROOT_PATH, message))

    def object(self, value: object, path: str, required: Sequence[str], optional: Sequence[str] = ()) -> dict | None:
        """Check an object: every required key present, no key outside ``required + optional``."""
        if not isinstance(value, dict):
            self.add(path, "expected an object")
            return None
        allowed = set(required) | set(optional)
        for key in value:
            if key not in allowed:
                self.add(join_path(path, key), "unknown key")
        for key in required:
            if key not in value:
                self.add(join_path(path, key), "missing required key")
        return value

    def integer(self, obj: dict, key: str, parent: str, minimum: int | None = None) -> int | None:
        if key not in obj:
            return None
        value = obj[key]
        path = join_path(parent, key)
        if not is_integer(value):
            self.add(path, f"expected an integer, got {json.dumps(value)}")
            return None
        if minimum is not None and value < minimum:
            self.add(path, f"must be >= {minimum}, got {json.dumps(value)}")
            return None
        return int(value)

    def number(
        self,
        obj: dict,
        key: str,
        parent: str,
        minimum: float | None = None,
        exclusive_minimum: float | None = None,
    ) -> float | None:
        if key not in obj:
            return None
        value = obj[key]
        path = join_path(parent, key)
        if not is_number(value):
            self.add(path, f"expected a number, got {json.dumps(value)}")
            return None
        if minimum is not None and value < minimum:
            self.add(path, f"must be >= {minimum}, got {json.dumps(value)}")
            return None
        if exclusive_minimum is not None and value <= exclusive_minimum:
            self.add(path, f"must be > {exclusive_minimum}, got {json.dumps(value)}")
            return None
        return value

    def string(self, obj: dict, key: str, parent: str, min_length: int = 0) -> str | None:
        if key not in obj:
            return None
        value = obj[key]
        path = join_path(parent, key)
        if not isinstance(value, str):
            self.add(path, f"expected a string, got {json.dumps(value)}")
            return None
        if len(value) < min_length:
            self.add(path, "must not be empty")
            return None
        return value

    def enum(self, obj: dict, key: str, parent: str, allowed: Sequence[str]) -> str | None:
        if key not in obj:
            return None
        value = obj[key]
        if not isinstance(value, str) or value not in allowed:
            self.add(join_path(parent, key), f"must be one of {', '.join(allowed)}, got {json.dumps(value)}")
            return None
        return value

    def integer_list(self, obj: dict, key: str, parent: str) -> list[int] | None:
        """An array whose items are all integers (e.g. ``ElevatorState.queue``)."""
        if key not in obj:
            return None
        value = obj[key]
        path = join_path(parent, key)
        if not isinstance(value, list):
            self.add(path, "expected an array of integers")
            return None
        result: list[int] = []
        for i, item in enumerate(value):
            if not is_integer(item):
                self.add(f"{path}[{i}]", f"expected an integer, got {json.dumps(item)}")
            else:
                result.append(int(item))
        return result if len(result) == len(value) else None
