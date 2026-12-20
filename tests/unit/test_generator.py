"""T5 acceptance tests: request generator (design 2.13, D19)."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from elevator.domain.config import BuildingConfig
from elevator.errors import InvalidInputError
from elevator.files.requests_csv import RequestsCsvReader, RequestsCsvWriter
from elevator.files.traffic import PROFILE_SHARES, TrafficSettings
from elevator.gen.generator import RequestGenerator
from tests import EXAMPLE_CONFIG

EXAMPLE = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
CONFIG = BuildingConfig.from_wire(EXAMPLE)


def generate(config: BuildingConfig = CONFIG, **traffic: object) -> list:
    return RequestGenerator(config, TrafficSettings(**traffic)).generate()


def config_with(building_floors: object, car_floors: object, initial: int, metadata: dict | None = None) -> BuildingConfig:
    """A one-car variant of the example, to test the lobby rule and empty trip lists."""
    data = copy.deepcopy(EXAMPLE)
    building = data["building"]
    building["floors"] = building_floors
    if metadata is None:
        building.pop("metadata")
    else:
        building["metadata"] = metadata
    car = building["elevators"][0]
    car.update(floors=car_floors, initial_floor=initial)
    building["elevators"] = [car]
    return BuildingConfig.from_wire(data)


class RequestGeneratorTest(unittest.TestCase):
    def test_same_seed_gives_identical_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "a.csv", Path(tmp) / "b.csv"
            RequestsCsvWriter().write(first, generate())
            RequestsCsvWriter().write(second, generate())
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_other_seed_gives_other_requests(self) -> None:
        self.assertNotEqual(generate(), generate(CONFIG.with_seed(43)))

    def test_count_ids_and_strictly_increasing_times(self) -> None:
        requests = generate(num_requests=500, duration_s=60)
        self.assertEqual(len(requests), 500)
        self.assertEqual([r.request_id for r in requests], [f"R{i}" for i in range(1, 501)])
        times = [r.time_ms for r in requests]
        self.assertTrue(all(a < b for a, b in zip(times, times[1:])))
        self.assertGreaterEqual(times[0], 0)

    def test_dense_requests_are_spread_by_one_ms(self) -> None:
        # 50 requests in 10 ms force equal draws: the +1 ms rule keeps the times strictly increasing.
        times = [r.time_ms for r in generate(num_requests=50, duration_s=0.01)]
        self.assertTrue(all(a < b for a, b in zip(times, times[1:])))

    def test_every_trip_is_servable(self) -> None:
        for profile in PROFILE_SHARES:
            with self.subTest(profile=profile):
                for r in generate(profile=profile, num_requests=300):
                    self.assertNotEqual(r.src, r.dst)
                    self.assertTrue(CONFIG.servable(r.src, r.dst), r)

    def test_output_is_a_valid_requests_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "requests.csv"
            requests = generate(profile="lunch", num_requests=200)
            RequestsCsvWriter().write(path, requests)
            self.assertEqual(RequestsCsvReader().read(path, CONFIG), requests)

    def test_shares_match_d19_for_each_profile(self) -> None:
        lobby = CONFIG.lobby_floor
        for profile, expected in PROFILE_SHARES.items():
            with self.subTest(profile=profile):
                requests = generate(profile=profile, num_requests=10_000)
                n = len(requests)
                from_share = sum(r.src == lobby for r in requests) / n
                to_share = sum(r.dst == lobby for r in requests) / n
                other_share = 1 - from_share - to_share
                for measured, target in zip((from_share, to_share, other_share), expected):
                    self.assertAlmostEqual(measured, target, delta=0.02)

    def test_lobby_rule(self) -> None:
        # No metadata and floor 0 exists: lobby 0. No floor 0: lowest floor (D19).
        self.assertEqual(config_with({"min": -1, "max": 5}, {"min": -1, "max": 5}, 0).lobby_floor, 0)
        self.assertEqual(config_with({"min": 3, "max": 9}, {"min": 3, "max": 9}, 3).lobby_floor, 3)
        lobby_5 = config_with({"min": 0, "max": 9}, {"min": 0, "max": 9}, 0, {"lobby_floor": 5})
        self.assertEqual(lobby_5.lobby_floor, 5)
        # About 90 % of up-peak trips start at that lobby.
        up = generate(lobby_5, profile="up_peak", num_requests=1000)
        self.assertGreater(sum(r.src == 5 for r in up), 800)

    def test_empty_needed_list_is_rejected(self) -> None:
        # The car stops only at floor 1: no trip from the lobby (0) can be served.
        no_lobby = config_with({"min": 0, "max": 1}, [1], 1)
        with self.assertRaises(InvalidInputError) as ctx:
            generate(no_lobby, profile="up_peak")
        self.assertIn("trips from the lobby", str(ctx.exception))
        # Two floors, one of them the lobby: no trip between other floors.
        two_floors = config_with({"min": 0, "max": 1}, {"min": 0, "max": 1}, 0)
        with self.assertRaises(InvalidInputError):
            generate(two_floors, profile="interfloor")
        # up_peak needs "other" trips too (10 %), so it is rejected as well.
        with self.assertRaises(InvalidInputError):
            generate(two_floors, profile="up_peak")


if __name__ == "__main__":
    unittest.main()
