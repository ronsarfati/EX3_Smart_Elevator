"""Motion table of one car: travel and brake times per distance (design 2.2, annex A).

The table is computed once per car with IEEE doubles in a fixed order of operations, then rounded
to integer milliseconds. After that, the algorithm only adds and compares integers (D16), so the
C++ port (compiled with ``-ffp-contract=off``) gets exactly the same values.
"""

from __future__ import annotations

import math

from elevator.timeutil import to_ms


class MotionTable:
    """``travel_ms[k]`` = time to travel ``k`` floors from stop to stop; ``brake_ms[k]`` = time after
    departure at which braking for a stop ``k`` floors away must begin (annex A table)."""

    def __init__(self, speed_milli: int, accel_milli: int, span: int) -> None:
        if speed_milli < 1 or accel_milli < 1:
            # Validation already rejects these values (D16); this guards against misuse.
            raise ValueError("speed and acceleration must be at least 0.001 (D16)")
        if span < 0:
            raise ValueError(f"span must be >= 0, got {span}")
        self._travel: list[int] = []
        self._brake: list[int] = []
        # Same operations, in the same order, as the C++ port (design 2.2).
        v = speed_milli / 1000.0
        a = accel_milli / 1000.0
        vv_a = (v * v) / a  # distance below which the car never reaches full speed
        for k in range(span + 1):
            travel_s, brake_s = self._times(k, v, a, vv_a)
            self._travel.append(to_ms(travel_s))
            self._brake.append(to_ms(brake_s))

    @staticmethod
    def _times(k: int, v: float, a: float, vv_a: float) -> tuple[float, float]:
        """Travel and brake-start times in seconds for a distance of ``k`` floors."""
        if k == 0:
            return 0.0, 0.0
        if k < vv_a:
            # Triangular profile: accelerate for half the distance, brake for the other half.
            r = math.sqrt(k / a)
            return 2.0 * r, r
        # Trapezoidal profile: cruise at v; braking starts after k / v seconds.
        return k / v + v / a, k / v

    @property
    def span(self) -> int:
        """Largest distance covered by the table."""
        return len(self._travel) - 1

    def travel_ms(self, k: int) -> int:
        """Stop-to-stop travel time for ``k`` floors (0 <= k <= span)."""
        self._check(k)
        return self._travel[k]

    def brake_ms(self, k: int) -> int:
        """Time after departure at which braking for a stop ``k`` floors away begins."""
        self._check(k)
        return self._brake[k]

    def to_wire(self) -> dict:
        """Both tables as plain integer lists (compared with the C++ tables, design 7.1)."""
        return {"travel_ms": list(self._travel), "brake_ms": list(self._brake)}

    def _check(self, k: int) -> None:
        if k < 0 or k > self.span:
            raise ValueError(f"distance {k} outside 0..{self.span}")
