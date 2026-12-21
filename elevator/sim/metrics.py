"""Run metrics computed from ``output.csv`` rows only (design 2.14, R18, R63, D8, D12).

Working from the rows (and nothing else) means the same code measures our simulator and any other
group's contract output file.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Sequence

from elevator.domain.messages import RETRY_SUFFIX
from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.output_csv import OutputRow


@dataclass(frozen=True, slots=True)
class RunMetrics:
    """Metric values of one run; times in seconds."""

    passengers: int
    mean_total_s: float
    mean_wait_s: float
    mean_ride_s: float
    p95_total_s: float
    max_total_s: float
    stops: int
    retries: int  # total number of retry request IDs (D8)
    max_retries_per_passenger: int  # worst refusal count of a single passenger (D8 refinement)
    passengers_with_retries: int  # passengers refused at least once (D8 refinement)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class _Trip:
    """Times of one passenger (all its request IDs), in ms."""

    first_assign_ms: int | None = None
    dropoff_ms: int | None = None
    final_id: str | None = None  # the request ID that was delivered


class MetricsCalculator:
    """Design 2.14: per passenger total = last DROPOFF - first ASSIGN, wait = PICKUP of the final ID
    - first ASSIGN, ride = DROPOFF - PICKUP of the final ID."""

    @staticmethod
    def compute(rows: Sequence[OutputRow]) -> RunMetrics:
        """Metrics of a run; ``InvalidInputError`` if a passenger is never delivered or if a delivered
        ID has no PICKUP (a file missing rows would otherwise give false results, D25)."""
        trips: dict[str, _Trip] = {}
        pickups: dict[str, int] = {}
        retry_ids: dict[str, set[str]] = {}  # base passenger ID -> its retry request IDs
        stops: set[tuple[str, int, int]] = set()
        for row in rows:
            base_id = RETRY_SUFFIX.sub("", row.request_id)
            if base_id != row.request_id:
                retry_ids.setdefault(base_id, set()).add(row.request_id)
            trip = trips.setdefault(base_id, _Trip())
            if row.event == "ASSIGN":
                if trip.first_assign_ms is None or row.time_ms < trip.first_assign_ms:
                    trip.first_assign_ms = row.time_ms
            elif row.event == "PICKUP":
                pickups[row.request_id] = row.time_ms
                stops.add((row.elevator_id, row.floor, row.time_ms))
            else:  # DROPOFF
                if trip.dropoff_ms is None or row.time_ms >= trip.dropoff_ms:
                    trip.dropoff_ms, trip.final_id = row.time_ms, row.request_id
                stops.add((row.elevator_id, row.floor, row.time_ms))

        totals, waits, rides = MetricsCalculator._durations(trips, pickups)
        retry_counts = [len(ids) for ids in retry_ids.values()]
        retry_fields = {
            "retries": sum(retry_counts),
            "max_retries_per_passenger": max(retry_counts, default=0),
            "passengers_with_retries": len(retry_counts),
        }
        n = len(totals)
        if n == 0:
            return RunMetrics(0, 0.0, 0.0, 0.0, 0.0, 0.0, len(stops), **retry_fields)
        ordered = sorted(totals)
        return RunMetrics(
            passengers=n,
            mean_total_s=sum(totals) / n / 1000,
            mean_wait_s=sum(waits) / n / 1000,
            mean_ride_s=sum(rides) / n / 1000,
            # Nearest-rank percentile: index ceil(0.95 n) - 1 of the sorted values.
            p95_total_s=ordered[math.ceil(0.95 * n) - 1] / 1000,
            max_total_s=ordered[-1] / 1000,
            stops=len(stops),
            **retry_fields,
        )

    @staticmethod
    def _durations(trips: dict[str, _Trip], pickups: dict[str, int]) -> tuple[list[int], list[int], list[int]]:
        """Total, wait and ride of every passenger, in ms; collects every problem before raising."""
        totals: list[int] = []
        waits: list[int] = []
        rides: list[int] = []
        issues: list[ValidationIssue] = []
        for base_id, trip in trips.items():
            if trip.first_assign_ms is None:
                issues.append(ValidationIssue(base_id, "passenger has no ASSIGN row"))
            elif trip.dropoff_ms is None or trip.final_id is None:
                issues.append(ValidationIssue(base_id, "passenger is never delivered (no DROPOFF row)"))
            elif trip.final_id not in pickups:
                issues.append(ValidationIssue(trip.final_id, "delivered request has no PICKUP row"))
            else:
                pickup = pickups[trip.final_id]
                totals.append(trip.dropoff_ms - trip.first_assign_ms)
                waits.append(pickup - trip.first_assign_ms)
                rides.append(trip.dropoff_ms - pickup)
        if issues:
            raise InvalidInputError(issues, source="output rows")
        return totals, waits, rides
