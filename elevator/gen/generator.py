"""Time-based request generator (TD7, R15, R16, D19), algorithm of design 2.13.

The random stream is ``random.Random(f"requests:{seed}")``: a string seed is hashed the same way on
every platform, and the name keeps this stream independent from the boarding draws (D20).
The order of the random calls is part of the specification: first the N times, then, request by
request, one ``random()`` and at most one ``choice()``.
"""

from __future__ import annotations

import random

from elevator.domain.config import BuildingConfig
from elevator.domain.messages import Request
from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.traffic import TrafficSettings
from elevator.timeutil import to_ms

Trip = tuple[int, int]


class RequestGenerator:
    """Builds the requests of one run from a configuration and traffic settings."""

    def __init__(self, config: BuildingConfig, traffic: TrafficSettings) -> None:
        self._config = config
        self._traffic = traffic

    def generate(self) -> list[Request]:
        """Return ``num_requests`` requests ``R1..RN`` with strictly increasing times."""
        from_list, to_list, other_list = self._trip_lists()
        self._check_needed_lists(from_list, to_list, other_list)
        share_from, share_to, _ = self._traffic.shares()
        lobby = self._config.lobby_floor

        rng = random.Random(f"requests:{self._config.seed}")
        times = self._draw_times(rng)
        requests: list[Request] = []
        for index, time_ms in enumerate(times):
            u = rng.random()
            if u < share_from:
                src, dst = lobby, rng.choice(from_list)
            elif u < share_from + share_to:
                src, dst = rng.choice(to_list), lobby
            else:
                src, dst = rng.choice(other_list)
            # IDs follow time order, so text order and numeric order never conflict (R59, D19).
            requests.append(Request(f"R{index + 1}", time_ms, src, dst))
        return requests

    def _draw_times(self, rng: random.Random) -> list[int]:
        """N uniform times in [0, duration], sorted, rounded to ms, then made strictly increasing."""
        duration_s = float(self._traffic.duration_s)
        times = sorted(to_ms(rng.uniform(0.0, duration_s)) for _ in range(self._traffic.num_requests))
        for i in range(1, len(times)):
            # D19: equal times are avoided by adding 1 ms, so the file order is unambiguous.
            times[i] = max(times[i], times[i - 1] + 1)
        return times

    def _trip_lists(self) -> tuple[list[int], list[int], list[Trip]]:
        """Servable destinations from the lobby, origins to the lobby, and other trips (sorted)."""
        config = self._config
        lobby = config.lobby_floor
        floors = [f for f in config.floors.floors if f != lobby]
        from_list = [f for f in floors if config.servable(lobby, f)]
        to_list = [f for f in floors if config.servable(f, lobby)]
        other_list = [(s, d) for s in floors for d in floors if s != d and config.servable(s, d)]
        return from_list, to_list, other_list

    def _check_needed_lists(self, from_list: list[int], to_list: list[int], other_list: list[Trip]) -> None:
        """A list is needed when its share is positive; an empty needed list cannot be drawn from."""
        shares = self._traffic.shares()
        names = ("trips from the lobby", "trips to the lobby", "trips between other floors")
        issues = [
            ValidationIssue("traffic.profile", f"profile '{self._traffic.profile}' needs {name}, but no elevator can serve one")
            for share, trips, name in zip(shares, (from_list, to_list, other_list), names)
            if share > 0 and not trips
        ]
        if issues:
            raise InvalidInputError(issues)
