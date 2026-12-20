"""T3 acceptance tests: strict JSON parsing and configuration validation (design 5.2)."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from elevator.errors import InvalidInputError
from elevator.files.config_validator import ConfigValidator, load_config
from elevator.files.strict_json import loads_strict
from tests import EXAMPLE_CONFIG

EXAMPLE = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))


def example() -> dict:
    """A fresh, mutable copy of the contract example."""
    return copy.deepcopy(EXAMPLE)


class StrictJsonTest(unittest.TestCase):
    def assert_rejected(self, text: str, fragment: str) -> None:
        with self.assertRaises(InvalidInputError) as ctx:
            loads_strict(text, "x.json")
        self.assertEqual(len(ctx.exception.issues), 1)
        self.assertEqual(ctx.exception.issues[0].path, "x.json")
        self.assertIn(fragment, ctx.exception.issues[0].message)

    def test_valid_json(self) -> None:
        self.assertEqual(loads_strict('{"a": [1, 2.5]}', "x.json"), {"a": [1, 2.5]})

    def test_duplicate_key(self) -> None:
        self.assert_rejected('{"seed": 1, "seed": 2}', "duplicate key 'seed'")

    def test_nested_duplicate_key(self) -> None:
        self.assert_rejected('{"a": {"b": 1, "b": 1}}', "duplicate key 'b'")

    def test_nan_and_infinity(self) -> None:
        self.assert_rejected('{"a": NaN}', "NaN")
        self.assert_rejected('{"a": Infinity}', "Infinity")
        self.assert_rejected('{"a": -Infinity}', "Infinity")

    def test_overflowing_number(self) -> None:
        self.assert_rejected('{"a": 1e400}', "too large")

    def test_syntax_error(self) -> None:
        self.assert_rejected('{"a": 1,}', "line 1")


class ConfigValidatorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.validator = ConfigValidator()

    def assert_one_issue(self, data: object, path: str, fragment: str = "") -> None:
        issues = self.validator.validate(data)
        self.assertEqual(len(issues), 1, [str(i) for i in issues])
        self.assertEqual(issues[0].path, path)
        self.assertIn(fragment, issues[0].message)

    def test_example_is_valid(self) -> None:
        self.assertEqual(self.validator.validate(example()), [])
        config = self.validator.build(example())
        self.assertEqual([e.id for e in config.elevators], ["E1", "E2"])

    def test_root_must_be_an_object(self) -> None:
        self.assert_one_issue([1, 2], "(root)", "expected an object")

    # --- schema rules ---------------------------------------------------------------------------

    def test_extra_key_at_each_level(self) -> None:
        cases = {
            "extra": lambda d: d,
            "building.extra": lambda d: d["building"],
            "building.metadata.extra": lambda d: d["building"]["metadata"],
            "building.floors.extra": lambda d: d["building"]["floors"],
            "building.elevators[0].extra": lambda d: d["building"]["elevators"][0],
            "building.elevators[1].boarding_time_s.extra": lambda d: d["building"]["elevators"][1]["boarding_time_s"],
        }
        for path, target in cases.items():
            with self.subTest(path=path):
                data = example()
                target(data)["extra"] = 1
                self.assert_one_issue(data, path, "unknown key")

    def test_missing_required_key(self) -> None:
        cases = {
            "seed": lambda d: d,
            "building.name": lambda d: d["building"],
            "building.elevators[0].door_open_s": lambda d: d["building"]["elevators"][0],
            "building.elevators[0].boarding_time_s.std": lambda d: d["building"]["elevators"][0]["boarding_time_s"],
        }
        for path, target in cases.items():
            with self.subTest(path=path):
                data = example()
                del target(data)[path.rsplit(".", 1)[-1]]
                self.assert_one_issue(data, path, "missing required key")

    def test_wrong_types(self) -> None:
        cases = [
            ("seed", lambda d: d.__setitem__("seed", "42"), "integer"),
            ("seed", lambda d: d.__setitem__("seed", 4.5), "integer"),
            ("building.name", lambda d: d["building"].__setitem__("name", 3), "string"),
            ("building.name", lambda d: d["building"].__setitem__("name", ""), "empty"),
            ("building.elevators", lambda d: d["building"].__setitem__("elevators", {}), "array"),
            ("building.elevators", lambda d: d["building"].__setitem__("elevators", []), "at least one"),
            ("building.metadata.building_type", lambda d: d["building"]["metadata"].__setitem__("building_type", "shop"), "one of"),
            ("building.metadata.occupants", lambda d: d["building"]["metadata"].__setitem__("occupants", -1), ">= 0"),
            ("building.elevators[0].max_persons", lambda d: d["building"]["elevators"][0].__setitem__("max_persons", 0), ">= 1"),
            ("building.elevators[0].door_close_s", lambda d: d["building"]["elevators"][0].__setitem__("door_close_s", -0.5), ">= 0"),
            ("building.elevators[0].max_speed_floors_per_s", lambda d: d["building"]["elevators"][0].__setitem__("max_speed_floors_per_s", 0), "> 0"),
            ("building.elevators[0].floors", lambda d: d["building"]["elevators"][0].__setitem__("floors", "all"), "range"),
            ("building.elevators[0].boarding_time_s", lambda d: d["building"]["elevators"][0].__setitem__("boarding_time_s", 1.2), "object"),
        ]
        for path, mutate, fragment in cases:
            with self.subTest(path=path, fragment=fragment):
                data = example()
                mutate(data)
                self.assert_one_issue(data, path, fragment)

    def test_integral_float_is_an_integer(self) -> None:
        data = example()
        data["seed"] = 42.0
        data["building"]["elevators"][0]["max_persons"] = 13.0
        self.assertEqual(self.validator.validate(data), [])

    def test_true_is_not_a_number(self) -> None:
        data = example()
        data["building"]["elevators"][0]["door_open_s"] = True
        self.assert_one_issue(data, "building.elevators[0].door_open_s", "expected a number")
        data = example()
        data["seed"] = False
        self.assert_one_issue(data, "seed", "expected an integer")

    def test_nan_in_file_is_rejected(self) -> None:
        text = EXAMPLE_CONFIG.read_text(encoding="utf-8").replace('"door_open_s": 2.0', '"door_open_s": NaN')
        with self.assertRaises(InvalidInputError):
            loads_strict(text, "config.json")

    def test_duplicate_key_in_file_is_rejected(self) -> None:
        text = EXAMPLE_CONFIG.read_text(encoding="utf-8").replace('"seed": 42,', '"seed": 42, "seed": 43,')
        with self.assertRaises(InvalidInputError) as ctx:
            loads_strict(text, "config.json")
        self.assertIn("duplicate key 'seed'", str(ctx.exception))

    def test_empty_floor_list(self) -> None:
        data = example()
        data["building"]["elevators"][1]["floors"] = []
        # The initial floor can no longer be checked, so only the empty list is reported.
        self.assert_one_issue(data, "building.elevators[1].floors", "at least one floor")

    def test_duplicate_floor(self) -> None:
        data = example()
        data["building"]["elevators"][1]["floors"] = [0, 10, 11, 10]
        self.assert_one_issue(data, "building.elevators[1].floors[3]", "duplicate floor 10")

    def test_non_integer_floor_in_list(self) -> None:
        data = example()
        data["building"]["elevators"][1]["floors"] = [0, 10, 10.5]
        self.assert_one_issue(data, "building.elevators[1].floors[2]", "integer")

    # --- K§13 rules -----------------------------------------------------------------------------

    def test_k13_1_unique_ids(self) -> None:
        data = example()
        data["building"]["elevators"][1]["id"] = "E1"
        self.assert_one_issue(data, "building.elevators[1].id", "K§13.1")

    def test_k13_2_floors_subset_of_building(self) -> None:
        data = example()
        data["building"]["elevators"][1]["floors"] = [0, 10, 21, 22]
        self.assert_one_issue(data, "building.elevators[1].floors", "K§13.2")

    def test_k13_3_initial_floor_in_car_floors(self) -> None:
        data = example()
        data["building"]["elevators"][1]["initial_floor"] = 5
        self.assert_one_issue(data, "building.elevators[1].initial_floor", "K§13.3")

    def test_k13_4_range_max_ge_min(self) -> None:
        data = example()
        data["building"]["floors"] = {"min": 20, "max": -2}
        # Car floors cannot be checked against an invalid building range: one issue only.
        self.assert_one_issue(data, "building.floors.max", "K§13.4")
        data = example()
        data["building"]["elevators"][0]["floors"] = {"min": 5, "max": 0}
        self.assert_one_issue(data, "building.elevators[0].floors.max", "K§13.4")

    def test_k13_5_boarding_min_le_mean(self) -> None:
        data = example()
        data["building"]["elevators"][0]["boarding_time_s"]["min"] = 1.5
        self.assert_one_issue(data, "building.elevators[0].boarding_time_s.min", "K§13.5")

    def test_k13_7_lobby_is_a_building_floor(self) -> None:
        data = example()
        data["building"]["metadata"]["lobby_floor"] = 30
        self.assert_one_issue(data, "building.metadata.lobby_floor", "K§13.7")

    # --- project rules: D16, D18, C9 ------------------------------------------------------------

    def test_d16_speed_rounding_to_zero(self) -> None:
        data = example()
        data["building"]["elevators"][0]["max_speed_floors_per_s"] = 0.0004
        self.assert_one_issue(data, "building.elevators[0].max_speed_floors_per_s", "D16")
        data = example()
        data["building"]["elevators"][0]["acceleration_floors_per_s2"] = 0.0004
        self.assert_one_issue(data, "building.elevators[0].acceleration_floors_per_s2", "D16")

    def test_d18_capacity_zero(self) -> None:
        data = example()
        data["building"]["elevators"][0]["max_weight_kg"] = 50
        self.assert_one_issue(data, "building.elevators[0].max_weight_kg", "D18")

    def test_c9_span_201(self) -> None:
        data = example()
        data["building"]["floors"] = {"min": 0, "max": 201}
        self.assert_one_issue(data, "building.floors", "C9")
        data = example()
        data["building"]["floors"] = {"min": -2, "max": 198}  # span 200 is accepted
        self.assertEqual(self.validator.validate(data), [])

    def test_c9_huge_range_is_not_expanded(self) -> None:
        data = example()
        data["building"]["floors"] = {"min": 0, "max": 10**12}
        self.assert_one_issue(data, "building.floors", "C9")

    def test_c9_at_most_16_elevators(self) -> None:
        data = example()
        car = data["building"]["elevators"][0]
        data["building"]["elevators"] = [dict(copy.deepcopy(car), id=f"E{i}") for i in range(17)]
        self.assert_one_issue(data, "building.elevators", "C9")

    # --- reporting ------------------------------------------------------------------------------

    def test_three_errors_give_three_issues_with_paths(self) -> None:
        data = example()
        data["extra"] = True
        data["building"]["elevators"][0]["initial_floor"] = 99
        data["building"]["elevators"][1]["boarding_time_s"]["std"] = -1
        paths = [issue.path for issue in self.validator.validate(data)]
        self.assertEqual(
            paths,
            ["extra", "building.elevators[0].initial_floor", "building.elevators[1].boarding_time_s.std"],
        )

    def test_build_raises_with_every_issue(self) -> None:
        data = example()
        data["seed"] = "x"
        data["building"]["name"] = ""
        with self.assertRaises(InvalidInputError) as ctx:
            self.validator.build(data)
        self.assertEqual(len(ctx.exception.issues), 2)


class LoadConfigTest(unittest.TestCase):
    def test_load_example(self) -> None:
        config = load_config(EXAMPLE_CONFIG)
        self.assertEqual(config.seed, 42)
        self.assertEqual(config.raw, EXAMPLE)

    def test_invalid_file_names_the_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            data = example()
            data["building"]["metadata"]["lobby_floor"] = 30
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(InvalidInputError) as ctx:
                load_config(path)
            self.assertEqual(ctx.exception.source, str(path))
            self.assertIn("bad.json: building.metadata.lobby_floor", ctx.exception.lines()[0])


if __name__ == "__main__":
    unittest.main()
