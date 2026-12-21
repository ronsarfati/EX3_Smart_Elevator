"""T12 tests of ``MetricsCalculator`` (design 2.14) on hand-written rows."""

import unittest

from elevator.errors import InvalidInputError
from elevator.files.output_csv import OutputRow
from elevator.sim.metrics import MetricsCalculator


def row(request_id: str, time_ms: int, event: str, floor: int, elevator_id: str = "E1", src: int = 0, dst: int = 7) -> OutputRow:
    return OutputRow(request_id, time_ms, src, dst, elevator_id, event, floor)


def trip(request_id: str, assign: int, pickup: int, dropoff: int, elevator_id: str = "E1") -> list[OutputRow]:
    return [
        row(request_id, assign, "ASSIGN", 0, elevator_id),
        row(request_id, pickup, "PICKUP", 0, elevator_id),
        row(request_id, dropoff, "DROPOFF", 7, elevator_id),
    ]


class MetricsTest(unittest.TestCase):
    def test_golden_rows(self) -> None:
        rows = trip("R1", 3100, 5100, 22217) + trip("R2", 9850, 22983, 40983, "E2")
        m = MetricsCalculator.compute(rows)
        self.assertEqual(m.passengers, 2)
        self.assertAlmostEqual(m.mean_total_s, (19117 + 31133) / 2 / 1000)
        self.assertAlmostEqual(m.mean_wait_s, (2000 + 13133) / 2 / 1000)
        self.assertAlmostEqual(m.mean_ride_s, (17117 + 18000) / 2 / 1000)
        self.assertEqual(m.max_total_s, 31.133)
        self.assertEqual(m.p95_total_s, 31.133)
        self.assertEqual(m.stops, 4)
        self.assertEqual(m.retries, 0)

    def test_retry_counted_from_first_assign_with_final_pickup(self) -> None:
        rows = [row("R5", 1000, "ASSIGN", 0)] + trip("R5-retry1", 8000, 12000, 20000, "E2")
        m = MetricsCalculator.compute(rows)
        self.assertEqual(m.passengers, 1)
        self.assertEqual(m.mean_total_s, 19.0)  # 20000 - 1000, not 20000 - 8000
        self.assertEqual(m.mean_wait_s, 11.0)  # PICKUP of the final ID - first ASSIGN
        self.assertEqual(m.mean_ride_s, 8.0)
        self.assertEqual(m.retries, 1)

    def test_stops_are_distinct_car_floor_time_triples(self) -> None:
        rows = [
            row("A", 0, "ASSIGN", 0), row("B", 0, "ASSIGN", 0),
            row("A", 1000, "PICKUP", 0), row("B", 1000, "PICKUP", 0),  # one stop, two rows
            row("A", 9000, "DROPOFF", 7), row("B", 9000, "DROPOFF", 7),  # one stop, two rows
        ]
        self.assertEqual(MetricsCalculator.compute(rows).stops, 2)

    def test_p95_nearest_rank(self) -> None:
        rows: list[OutputRow] = []
        for i in range(1, 21):  # totals 1..20 s
            rows += trip(f"R{i}", 0, 0, i * 1000)
        m = MetricsCalculator.compute(rows)
        self.assertEqual(m.p95_total_s, 19.0)  # index ceil(0.95 * 20) - 1 = 18
        self.assertEqual(m.max_total_s, 20.0)

    def test_empty_rows(self) -> None:
        m = MetricsCalculator.compute([])
        self.assertEqual((m.passengers, m.mean_total_s, m.stops, m.retries), (0, 0.0, 0, 0))

    def test_missing_pickup_or_dropoff_is_invalid(self) -> None:
        with self.assertRaises(InvalidInputError):
            MetricsCalculator.compute([row("R1", 0, "ASSIGN", 0), row("R1", 9000, "DROPOFF", 7)])
        with self.assertRaises(InvalidInputError):
            MetricsCalculator.compute([row("R1", 0, "ASSIGN", 0), row("R1", 1000, "PICKUP", 0)])

    def test_to_dict_has_every_field(self) -> None:
        keys = set(MetricsCalculator.compute(trip("R1", 0, 1, 2)).to_dict())
        self.assertEqual(keys, {"passengers", "mean_total_s", "mean_wait_s", "mean_ride_s", "p95_total_s", "max_total_s", "stops", "retries",
                                "max_retries_per_passenger", "passengers_with_retries"})


if __name__ == "__main__":
    unittest.main()
