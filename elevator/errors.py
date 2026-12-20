"""Project exceptions (design section 5).

Every error raised on purpose by the project derives from ``ElevatorError`` so that the CLI can map
it to an exit code: ``InvalidInputError`` -> 2 (bad file or entry, D25), any other ``ElevatorError`` -> 1.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """One validation error: where it is (``path``) and what is wrong (``message``).

    Example: ``ValidationIssue("building.elevators[1].initial_floor", "not one of the elevator's floors")``.
    """

    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


class ElevatorError(Exception):
    """Base class of every project error."""


class InvalidInputError(ElevatorError):
    """A file, message or GUI entry breaks the contract or a K§13 rule (D25).

    It carries *every* issue found, so the user can fix the whole file at once.
    ``source`` (optional) names the file the issues belong to, for the CLI messages.
    """

    def __init__(self, issues: Sequence[ValidationIssue], source: str | None = None) -> None:
        self.issues: list[ValidationIssue] = list(issues)
        self.source = source
        super().__init__("\n".join(self.lines()))

    def lines(self) -> list[str]:
        """One printable line per issue, prefixed with the source file when known."""
        prefix = f"{self.source}: " if self.source else ""
        return [f"{prefix}{issue}" for issue in self.issues]


class NotConfiguredError(ElevatorError):
    """An allocator was used before ``configure``."""


class UnknownElevatorError(ElevatorError):
    """Unknown ``elevator_id``, or a car that does not serve ``src`` and ``dst`` (R71)."""


class NoEligibleCarError(ElevatorError):
    """No car serves both floors of a request (R69 should prevent it)."""


class PlanningError(ElevatorError):
    """The stop planner left passengers after its 3 passes (bug guard, design 2.4)."""


class SimulationError(ElevatorError):
    """A simulator invariant is broken: capacity, stall, too many retries, invalid decision."""


class EspLinkError(ElevatorError):
    """HTTP timeout, connection error or non-200 status on the ESP link."""


class InvalidResponseError(EspLinkError):
    """The ESP answer is not a valid ``Response`` for the request that was sent."""


class CppCoreError(ElevatorError):
    """No compiler, compile failure, or ``alloc_cli`` died or wrote invalid JSON."""
