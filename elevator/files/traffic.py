"""Optional generator settings ``traffic.json`` (D5, D19, design C8).

The contract forbids extra keys (R36), so traffic parameters live in this separate, optional file:
``{"profile": "up_peak", "duration_s": 600, "num_requests": 50}``. Every key is optional.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.strict_json import JsonChecker, loads_strict

# D19 trip shares: (from lobby, to lobby, between other floors).
PROFILE_SHARES: dict[str, tuple[float, float, float]] = {
    "up_peak": (0.90, 0.0, 0.10),
    "down_peak": (0.0, 0.90, 0.10),
    "lunch": (0.45, 0.45, 0.10),
    "interfloor": (0.0, 0.0, 1.0),
}
MAX_REQUESTS = 100_000


@dataclass(frozen=True, slots=True)
class TrafficSettings:
    """Generator settings; the defaults are those of design C8 (used when there is no file)."""

    profile: str = "up_peak"
    duration_s: float = 600.0
    num_requests: int = 50

    def __post_init__(self) -> None:
        if self.profile not in PROFILE_SHARES:
            raise ValueError(f"unknown traffic profile {self.profile!r}")

    def shares(self) -> tuple[float, float, float]:
        """(from lobby, to lobby, other) shares of the profile (D19)."""
        return PROFILE_SHARES[self.profile]


def load_traffic(path: Path | None) -> TrafficSettings:
    """Read a traffic file, or return the defaults when ``path`` is ``None``."""
    if path is None:
        return TrafficSettings()
    source = str(path)
    data = loads_strict(path.read_text(encoding="utf-8"), source)
    checker = JsonChecker()
    settings = checker.object(data, "", required=(), optional=("profile", "duration_s", "num_requests"))
    if settings is None:
        raise InvalidInputError(checker.issues, source=source)
    defaults = TrafficSettings()
    profile = checker.enum(settings, "profile", "", tuple(PROFILE_SHARES))
    duration_s = checker.number(settings, "duration_s", "", exclusive_minimum=0)
    num_requests = checker.integer(settings, "num_requests", "", minimum=1)
    if num_requests is not None and num_requests > MAX_REQUESTS:
        checker.issues.append(ValidationIssue("num_requests", f"must be <= {MAX_REQUESTS}, got {num_requests}"))
    if checker.issues:
        raise InvalidInputError(checker.issues, source=source)
    return TrafficSettings(
        profile=profile if profile is not None else defaults.profile,
        duration_s=float(duration_s) if duration_s is not None else defaults.duration_s,
        num_requests=num_requests if num_requests is not None else defaults.num_requests,
    )
