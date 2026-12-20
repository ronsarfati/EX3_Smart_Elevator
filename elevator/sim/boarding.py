"""Boarding-time draws (design 2.12, D20).

One standard normal value ``z`` is drawn per passenger, in file order, *before* the run. The draws
therefore do not depend on the allocation: every method faces exactly the same passengers.
"""

from __future__ import annotations

import math
import random

from elevator.domain.config import BoardingSpec


class BoardingSampler:
    """The ``boarding`` random stream of a run, independent from the ``requests`` stream (D20)."""

    def __init__(self, seed: int) -> None:
        # A named string seed gives the same stream on every platform and keeps it separate from
        # the generator's stream ("requests:<seed>").
        self._rng = random.Random(f"boarding:{seed}")

    def next_z(self) -> float:
        """Next standard normal draw (one per passenger)."""
        return self._rng.normalvariate(0.0, 1.0)

    @staticmethod
    def boarding_ms(spec: BoardingSpec, z: float) -> int:
        """Boarding time in a car with ``spec``: ``max(min, mean + std * z)`` rounded to ms (D20)."""
        return max(spec.min_ms, math.floor(spec.mean_ms + spec.std_ms * z + 0.5))
