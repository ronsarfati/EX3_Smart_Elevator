"""T6 acceptance tests: motion table (design 2.2, annex A)."""

import unittest

from elevator.core.motion import MotionTable


def e1_table() -> MotionTable:
    """E1 of the contract example: 0.8 floors/s, 0.3 floors/s^2, floors -2..20 (span 22)."""
    return MotionTable(speed_milli=800, accel_milli=300, span=22)


def e2_table() -> MotionTable:
    """E2 of the contract example: 1.2 floors/s, 0.4 floors/s^2, floors 0..20 (span 20)."""
    return MotionTable(speed_milli=1200, accel_milli=400, span=20)


class MotionTableValuesTest(unittest.TestCase):
    def test_check_values_of_design_2_2(self) -> None:
        # E1: T(7) = 7/0.8 + 0.8/0.3 = 8.75 + 2.6667 = 11.41667 s; T(12) = 15 + 2.6667 = 17.66667 s.
        self.assertEqual(e1_table().travel_ms(7), 11417)
        self.assertEqual(e1_table().travel_ms(12), 17667)
        # E2: T(10) = 10/1.2 + 1.2/0.4 = 8.3333 + 3 = 11.3333 s; T(12) = 10 + 3 = 13 s.
        self.assertEqual(e2_table().travel_ms(10), 11333)
        self.assertEqual(e2_table().travel_ms(12), 13000)

    def test_triangular_profile_by_hand_e1(self) -> None:
        # v^2/a = 0.64 / 0.3 = 2.1333, so k = 1 and k = 2 never reach full speed.
        # k = 1: r = sqrt(1 / 0.3) = 1.825742 s -> T = 2r = 3.651484 s, B = r.
        # k = 2: r = sqrt(2 / 0.3) = 2.581989 s -> T = 5.163978 s, B = r.
        table = e1_table()
        self.assertEqual(table.travel_ms(1), 3651)
        self.assertEqual(table.brake_ms(1), 1826)
        self.assertEqual(table.travel_ms(2), 5164)
        self.assertEqual(table.brake_ms(2), 2582)

    def test_trapezoidal_brake_start_by_hand(self) -> None:
        # k = 3 >= 2.1333: T = 3/0.8 + 0.8/0.3 = 6.41667 s, braking starts at 3/0.8 = 3.75 s.
        table = e1_table()
        self.assertEqual(table.travel_ms(3), 6417)
        self.assertEqual(table.brake_ms(3), 3750)
        self.assertEqual(table.brake_ms(7), 8750)
        # E2, k = 10: braking starts at 10/1.2 = 8.3333 s.
        self.assertEqual(e2_table().brake_ms(10), 8333)

    def test_zero_distance(self) -> None:
        self.assertEqual(e1_table().travel_ms(0), 0)
        self.assertEqual(e1_table().brake_ms(0), 0)


class MotionTablePropertiesTest(unittest.TestCase):
    def tables(self) -> list[MotionTable]:
        # The two example cars plus slow/fast extremes to exercise both profiles.
        return [e1_table(), e2_table(), MotionTable(1, 1, 200), MotionTable(10000, 50, 200), MotionTable(5000, 10000, 3)]

    def test_non_decreasing(self) -> None:
        for table in self.tables():
            wire = table.to_wire()
            for name in ("travel_ms", "brake_ms"):
                values = wire[name]
                self.assertEqual(values, sorted(values), name)

    def test_brake_never_after_arrival(self) -> None:
        for table in self.tables():
            for k in range(table.span + 1):
                self.assertLessEqual(table.brake_ms(k), table.travel_ms(k))

    def test_to_wire_shape(self) -> None:
        wire = e2_table().to_wire()
        self.assertEqual(sorted(wire), ["brake_ms", "travel_ms"])
        self.assertEqual(len(wire["travel_ms"]), 21)
        self.assertTrue(all(isinstance(x, int) for x in wire["travel_ms"] + wire["brake_ms"]))

    def test_distance_outside_table_rejected(self) -> None:
        table = e2_table()
        with self.assertRaises(ValueError):
            table.travel_ms(21)
        with self.assertRaises(ValueError):
            table.brake_ms(-1)

    def test_too_small_speed_or_acceleration_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MotionTable(0, 300, 5)
        with self.assertRaises(ValueError):
            MotionTable(800, 0, 5)


if __name__ == "__main__":
    unittest.main()
