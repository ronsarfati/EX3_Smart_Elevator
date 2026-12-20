"""T2 acceptance tests: time conversions and domain value objects (design 5.1)."""

import json
import unittest

from elevator.domain.config import BuildingConfig, FloorSet, effective_capacity
from elevator.domain.messages import ElevatorState, Request, Response
from elevator.errors import UnknownElevatorError
from elevator.timeutil import format_ms, seconds, to_ms
from tests import EXAMPLE_CONFIG


def example_config() -> BuildingConfig:
    return BuildingConfig.from_wire(json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8")))


class TimeUtilTest(unittest.TestCase):
    def test_to_ms(self) -> None:
        self.assertEqual(to_ms(3.10), 3100)
        self.assertEqual(to_ms(0.8), 800)
        self.assertEqual(to_ms(9.85), 9850)
        self.assertEqual(to_ms(0), 0)
        self.assertEqual(to_ms(0.0004), 0)  # below the 1/1000 resolution (D16)
        self.assertEqual(to_ms(0.0015), 2)  # half rounds up

    def test_format_ms(self) -> None:
        self.assertEqual(format_ms(22217), "22.217")
        self.assertEqual(format_ms(5), "0.005")
        self.assertEqual(format_ms(0), "0.000")
        self.assertEqual(format_ms(3100), "3.100")

    def test_format_ms_rejects_negative(self) -> None:
        with self.assertRaises(ValueError):
            format_ms(-1)

    def test_seconds(self) -> None:
        self.assertEqual(seconds(22217), 22.217)


class FloorSetTest(unittest.TestCase):
    def test_from_range(self) -> None:
        floors = FloorSet.from_wire({"min": -2, "max": 3})
        self.assertEqual(floors.floors, (-2, -1, 0, 1, 2, 3))
        self.assertEqual((floors.min(), floors.max(), floors.span()), (-2, 3, 5))

    def test_from_list_is_sorted(self) -> None:
        floors = FloorSet.from_wire([12, 0, 10, 11])
        self.assertEqual(floors.floors, (0, 10, 11, 12))
        self.assertTrue(floors.contains(10))
        self.assertFalse(floors.contains(5))
        self.assertEqual(floors.span(), 12)

    def test_empty_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            FloorSet(())


class BuildingConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = example_config()

    def test_capacity_d18(self) -> None:
        e1, e2 = self.config.elevators
        self.assertEqual(e1.capacity, 13)  # min(13, floor(1000 / 75) = 13)
        self.assertEqual(e2.capacity, 20)  # min(20, floor(1600 / 75) = 21)
        self.assertEqual(effective_capacity(20, 50), 0)

    def test_values_rounded_to_ms(self) -> None:
        e1 = self.config.elevator("E1")
        self.assertEqual((e1.door_open_ms, e1.door_close_ms), (2000, 2500))
        self.assertEqual((e1.speed_milli, e1.accel_milli), (800, 300))
        self.assertEqual((e1.boarding.mean_ms, e1.boarding.std_ms, e1.boarding.min_ms), (1200, 300, 300))

    def test_lookup_and_servable(self) -> None:
        self.assertEqual(self.config.index_of("E2"), 1)
        self.assertTrue(self.config.elevator("E2").serves(0, 12))
        self.assertFalse(self.config.elevator("E2").serves(0, 7))
        self.assertTrue(self.config.servable(0, 7))
        self.assertFalse(self.config.servable(0, 21))
        with self.assertRaises(UnknownElevatorError):
            self.config.index_of("E9")

    def test_lobby(self) -> None:
        self.assertEqual(self.config.lobby_floor, 0)
        self.assertEqual(self.config.name, "Ariel Tower")

    def test_with_seed_replaces_raw_seed(self) -> None:
        other = self.config.with_seed(7)
        self.assertEqual((other.seed, other.raw["seed"]), (7, 7))
        self.assertEqual((self.config.seed, self.config.raw["seed"]), (42, 42))


class MessagesTest(unittest.TestCase):
    def test_request_round_trip(self) -> None:
        wire = {"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 7}
        request = Request.from_wire(wire)
        self.assertEqual(request, Request("R1", 3100, 0, 7))
        self.assertEqual(request.to_wire(), wire)
        self.assertEqual(Request.from_wire(request.to_wire()), request)

    def test_response_round_trip(self) -> None:
        wire = {"request_id": "R1", "elevator_id": "E1"}
        self.assertEqual(Response.from_wire(wire).to_wire(), wire)

    def test_state_round_trip(self) -> None:
        wire = {"elevator_id": "E1", "time_s": 22.217, "floor": 7, "queue": [7, 0], "persons": 1, "load_kg": 75.0}
        state = ElevatorState.from_wire(wire)
        self.assertEqual(state.queue, (7, 0))
        self.assertEqual(state.to_wire(), wire)
        self.assertEqual(ElevatorState.from_wire(state.to_wire()), state)

    def test_state_omits_none_fields(self) -> None:
        state = ElevatorState("E1", 5100, 0, ())
        self.assertEqual(state.to_wire(), {"elevator_id": "E1", "time_s": 5.1, "floor": 0, "queue": []})

    def test_integral_floats_are_accepted(self) -> None:
        # D25: an integer field accepts a JSON number with zero fraction.
        request = Request.from_wire({"request_id": "R1", "time_s": 1, "src": 0.0, "dst": 7.0})
        self.assertEqual((request.src, request.dst), (0, 7))
        self.assertIsInstance(request.src, int)


if __name__ == "__main__":
    unittest.main()
