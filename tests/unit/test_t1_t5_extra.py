"""Independent tests of tasks T1-T5 (tester), written against the specification, not the code.

Sources: docs/design.md 2.1, 2.11, 2.13, 5.1-5.3, 7.4, 11; docs/decisions.md D8, D16, D18, D19, D20,
D24, D25; docs/contract/CONTRACT.md K§2-K§13 and the contract schema.

Each test names what it covers. Tests whose name contains ``documents_`` pin down the *current*
behaviour on a point the specification leaves open (reported to the orchestrator as an ambiguity),
so that a later change is a conscious decision.
"""

from __future__ import annotations

import copy
import json
import math
import tempfile
import unittest
from pathlib import Path

from elevator.domain.config import BuildingConfig, FloorSet, effective_capacity
from elevator.domain.messages import Request
from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.config_validator import ConfigValidator, load_config
from elevator.files.message_log import MessageLog
from elevator.files.message_validator import MessageValidator
from elevator.files.output_csv import OutputCsvReader
from elevator.files.requests_csv import RequestsCsvReader, RequestsCsvWriter
from elevator.files.strict_json import is_integer, is_number, loads_strict
from elevator.files.traffic import TrafficSettings, load_traffic
from elevator.gen.generator import RequestGenerator
from elevator.timeutil import format_ms, to_ms

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = json.loads((REPO / "docs" / "contract" / "example.config.json").read_text(encoding="utf-8"))
HEADER = b"request_id,time_s,src,dst\n"


def example() -> dict:
    return copy.deepcopy(EXAMPLE)


def e1(data: dict) -> dict:
    return data["building"]["elevators"][0]


def e2(data: dict) -> dict:
    return data["building"]["elevators"][1]


def issues_of(data: object) -> list[ValidationIssue]:
    return ConfigValidator().validate(data)


def paths_of(data: object) -> list[str]:
    return [issue.path for issue in issues_of(data)]


def split_config() -> BuildingConfig:
    """Hand-made config: E1 serves 0..9, E2 serves 0 and 10..20. Trip 5 -> 15 exists but is unservable."""
    data = example()
    data["building"]["floors"] = {"min": 0, "max": 20}
    data["building"]["metadata"] = {"lobby_floor": 0}
    e1(data)["floors"] = {"min": 0, "max": 9}
    return ConfigValidator().build(data)


EXAMPLE_CONFIG = BuildingConfig.from_wire(EXAMPLE)


class TempDir(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, data: bytes) -> Path:
        path = self.dir / name
        path.write_bytes(data)
        return path


# ------------------------------------------------------------------------------------------------
# D25 number rules and strict JSON
# ------------------------------------------------------------------------------------------------


class NumberRulesTest(unittest.TestCase):
    """Covers D25 (bool is not a number, NaN/Infinity, text), design 5.2 (3.0 is an integer)."""

    def test_is_number_and_is_integer_truth_table(self) -> None:
        """Covers D25, design 5.2 number rules."""
        self.assertFalse(is_number(True))
        self.assertFalse(is_number(False))
        self.assertFalse(is_number(float("nan")))
        self.assertFalse(is_number(float("inf")))
        self.assertFalse(is_number("3"))
        self.assertFalse(is_number(None))
        self.assertTrue(is_number(0))
        self.assertTrue(is_number(-2.5))
        self.assertTrue(is_integer(3.0))
        self.assertTrue(is_integer(-0.0))
        self.assertFalse(is_integer(3.5))
        self.assertFalse(is_integer(True))
        self.assertFalse(is_integer("3"))

    def test_bool_rejected_in_every_numeric_field_kind(self) -> None:
        """Covers D25 (true/false never numbers) for integer, number, floor-list and boarding fields."""
        data = example()
        data["seed"] = True
        e1(data)["max_persons"] = False
        e1(data)["door_open_s"] = True
        e1(data)["boarding_time_s"]["std"] = False
        e2(data)["floors"] = [0, True, 10]
        data["building"]["metadata"]["lobby_floor"] = True
        paths = paths_of(data)
        for expected in (
            "seed",
            "building.elevators[0].max_persons",
            "building.elevators[0].door_open_s",
            "building.elevators[0].boarding_time_s.std",
            "building.elevators[1].floors[1]",
            "building.metadata.lobby_floor",
        ):
            self.assertIn(expected, paths)

    def test_integral_floats_accepted_wherever_an_integer_is_required(self) -> None:
        """Covers design 5.2 ("3.0" accepted as integer, JSON Schema 2020-12), D25."""
        data = example()
        data["seed"] = 42.0
        data["building"]["floors"] = {"min": -2.0, "max": 20.0}
        data["building"]["metadata"]["lobby_floor"] = 0.0
        data["building"]["metadata"]["occupants"] = 900.0
        e1(data)["initial_floor"] = 0.0
        e1(data)["max_persons"] = 13.0
        e2(data)["floors"] = [0.0, 10.0, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]
        self.assertEqual(issues_of(data), [])
        config = ConfigValidator().build(data)
        self.assertEqual(config.seed, 42)
        self.assertIsInstance(config.seed, int)
        self.assertEqual(config.floors.min(), -2)
        self.assertEqual(config.elevators[0].capacity, 13)
        self.assertEqual(config.elevators[1].floors.floors[:2], (0, 10))
        self.assertTrue(all(isinstance(f, int) for f in config.elevators[1].floors.floors))

    def test_non_integral_floats_rejected_for_integers(self) -> None:
        """Covers K§4-K§7 integer types, D25."""
        data = example()
        data["seed"] = 42.5
        e1(data)["initial_floor"] = 0.5
        data["building"]["floors"] = {"min": -2, "max": 20.1}
        paths = paths_of(data)
        self.assertIn("seed", paths)
        self.assertIn("building.elevators[0].initial_floor", paths)
        self.assertIn("building.floors.max", paths)

    def test_text_in_numeric_fields_rejected(self) -> None:
        """Covers D25 (text in numeric fields)."""
        data = example()
        e1(data)["max_weight_kg"] = "1000"
        e1(data)["initial_floor"] = "0"
        self.assertEqual(
            sorted(paths_of(data)),
            ["building.elevators[0].initial_floor", "building.elevators[0].max_weight_kg"],
        )

    def test_nan_infinity_in_config_file_rejected(self) -> None:
        """Covers D25 (NaN, Infinity), design 5.2 loads_strict."""
        for token in ("NaN", "Infinity", "-Infinity", "1e400", "-1e400"):
            with self.subTest(token=token):
                text = json.dumps(EXAMPLE).replace('"door_open_s": 2.0', f'"door_open_s": {token}')
                self.assertIn(token, text)
                with self.assertRaises(InvalidInputError):
                    loads_strict(text, "cfg")

    def test_duplicate_key_inside_an_elevator_and_inside_boarding(self) -> None:
        """Covers D25 (duplicate JSON keys) at deep levels."""
        text = json.dumps(EXAMPLE).replace('"max_persons": 13,', '"max_persons": 13, "max_persons": 14,')
        with self.assertRaises(InvalidInputError) as ctx:
            loads_strict(text, "cfg")
        self.assertIn("max_persons", str(ctx.exception))
        text = json.dumps(EXAMPLE).replace('"std": 0.3,', '"std": 0.3, "std": 0.3,')
        with self.assertRaises(InvalidInputError):
            loads_strict(text, "cfg")

    def test_duplicate_key_in_traffic_file_and_message_log(self) -> None:
        """Covers D25 (duplicate keys) in every JSON reader."""
        with tempfile.TemporaryDirectory() as tmp:
            traffic = Path(tmp) / "t.json"
            traffic.write_text('{"profile": "lunch", "profile": "up_peak"}', encoding="utf-8")
            with self.assertRaises(InvalidInputError):
                load_traffic(traffic)
            log = Path(tmp) / "m.jsonl"
            log.write_text('{"type": "state", "type": "config"}\n', encoding="utf-8")
            with self.assertRaises(InvalidInputError):
                MessageLog.read(log)

    def test_negative_zero_floor_is_floor_zero(self) -> None:
        """Covers design 5.2 (integral floats): -0.0 is the integer 0."""
        data = example()
        e1(data)["initial_floor"] = -0.0
        self.assertEqual(issues_of(data), [])
        self.assertEqual(ConfigValidator().build(data).elevators[0].initial_floor, 0)

    def test_integer_too_large_for_a_double_is_an_issue_not_a_crash(self) -> None:
        """Covers D25 ("reject the whole file, listing every error"), design 11 (exit 2, never a crash).

        The schema accepts any integer as ``seed``; the validator must return issues or accept,
        never raise. Currently raises OverflowError from math.isfinite (BUG, see report).
        """
        data = example()
        data["seed"] = 10**400
        try:
            issues = issues_of(data)
        except OverflowError as exc:  # pragma: no cover - documents the bug
            self.fail(f"validate() crashed with OverflowError instead of reporting an issue: {exc}")
        self.assertIsInstance(issues, list)

    def test_integer_with_more_than_4300_digits_is_invalid_input(self) -> None:
        """Covers D25 / design 5.2 (loads_strict raises InvalidInputError for bad JSON numbers).

        Python refuses to convert integers with more than 4300 digits (ValueError). The strict
        parser must turn that into InvalidInputError (BUG, see report).
        """
        text = '{"seed": ' + "1" * 5000 + "}"
        with self.assertRaises(InvalidInputError):
            loads_strict(text, "cfg")

    def test_documents_utf8_bom_in_config_is_rejected(self) -> None:
        """Covers K§11/R57 (UTF-8). Ambiguity: RFC 8259 allows parsers to ignore a BOM; ours rejects it cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            path.write_bytes(b"\xef\xbb\xbf" + json.dumps(EXAMPLE).encode("utf-8"))
            with self.assertRaises(InvalidInputError):
                load_config(path)

    def test_non_utf8_config_is_invalid_input(self) -> None:
        """Covers D25, design 11 (bad file -> InvalidInputError)."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            path.write_bytes(json.dumps(EXAMPLE).replace("Ariel Tower", "Tour\xe9").encode("latin-1"))
            with self.assertRaises(InvalidInputError):
                load_config(path)


# ------------------------------------------------------------------------------------------------
# Configuration: several errors, every K§13 rule, D16, D18, C9 boundaries
# ------------------------------------------------------------------------------------------------


class MultipleErrorsTest(unittest.TestCase):
    """Covers D25: every error, at every level, reported at once with its path."""

    def test_errors_at_six_levels_all_reported(self) -> None:
        """Covers D25, K§2 (extra key), K§5-K§7, K§13.3, K§13.5, K§13.7, D16."""
        data = example()
        data["extra"] = 1                                                  # root
        data["building"]["name"] = ""                                      # building
        data["building"]["metadata"]["building_type"] = "castle"           # metadata
        data["building"]["metadata"]["lobby_floor"] = 50                   # K§13.7
        e1(data)["max_persons"] = 0                                        # elevator 0
        e1(data)["max_speed_floors_per_s"] = 0.0004                        # D16
        e2(data)["initial_floor"] = 5                                      # K§13.3
        e2(data)["boarding_time_s"]["min"] = 2.0                           # K§13.5
        e2(data)["floors"].append(99)                                      # K§13.2
        expected = {
            "extra",
            "building.name",
            "building.metadata.building_type",
            "building.metadata.lobby_floor",
            "building.elevators[0].max_persons",
            "building.elevators[0].max_speed_floors_per_s",
            "building.elevators[1].initial_floor",
            "building.elevators[1].boarding_time_s.min",
            "building.elevators[1].floors",
        }
        paths = paths_of(data)
        self.assertEqual(set(paths), expected)
        self.assertEqual(len(paths), len(expected))
        with self.assertRaises(InvalidInputError) as ctx:
            ConfigValidator().build(data)
        self.assertEqual(len(ctx.exception.issues), len(expected))

    def test_missing_keys_at_three_levels(self) -> None:
        """Covers K§4, K§5, K§7 required keys, D25."""
        data = example()
        del data["seed"]
        del data["building"]["name"]
        del e2(data)["door_close_s"]
        del e1(data)["boarding_time_s"]["mean"]
        self.assertEqual(
            set(paths_of(data)),
            {
                "seed",
                "building.name",
                "building.elevators[1].door_close_s",
                "building.elevators[0].boarding_time_s.mean",
            },
        )

    def test_load_config_lists_every_issue_with_source(self) -> None:
        """Covers D25 (file rejected, all errors listed), design 5.2 load_config."""
        data = example()
        data["seed"] = "x"
        e1(data)["door_open_s"] = -1
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(InvalidInputError) as ctx:
                load_config(path)
        self.assertEqual(len(ctx.exception.issues), 2)
        self.assertEqual(ctx.exception.source, str(path))
        self.assertTrue(all(line.startswith(str(path)) for line in ctx.exception.lines()))


class K13RulesTest(unittest.TestCase):
    """Covers every rule of K§13 (1-5, 7 on the configuration; 6, 8 on messages and CSV)."""

    def test_k13_1_three_equal_ids_give_two_issues(self) -> None:
        """Covers K§13.1."""
        data = example()
        third = copy.deepcopy(e1(data))
        e2(data)["id"] = "E1"
        data["building"]["elevators"].append(third)
        issues = issues_of(data)
        self.assertEqual([i.path for i in issues], ["building.elevators[1].id", "building.elevators[2].id"])

    def test_k13_1_ids_are_case_sensitive(self) -> None:
        """Covers K§13.1 (string equality, "E1" != "e1")."""
        data = example()
        e2(data)["id"] = "e1"
        self.assertEqual(issues_of(data), [])

    def test_k13_2_list_and_range_forms(self) -> None:
        """Covers K§13.2 with both Floors forms (K§3)."""
        data = example()
        data["building"]["floors"] = [0, 1, 2, 10]
        data["building"]["metadata"]["lobby_floor"] = 0
        e1(data)["floors"] = {"min": 0, "max": 2}          # subset: OK
        e2(data)["floors"] = [0, 10, 11]                   # 11 is not a building floor
        e2(data)["initial_floor"] = 10
        issues = issues_of(data)
        self.assertEqual([i.path for i in issues], ["building.elevators[1].floors"])
        self.assertIn("11", issues[0].message)

    def test_k13_2_range_car_on_list_building_with_a_gap(self) -> None:
        """Covers K§13.2: a car range crossing a gap of a list-form building is not a subset."""
        data = example()
        data["building"]["floors"] = [0, 1, 3]
        data["building"]["metadata"]["lobby_floor"] = 0
        e1(data)["floors"] = {"min": 0, "max": 3}  # contains 2, missing in the building
        data["building"]["elevators"] = [e1(data)]
        self.assertEqual(paths_of(data), ["building.elevators[0].floors"])

    def test_k13_3_initial_floor_skipped_by_list_car(self) -> None:
        """Covers K§13.3 (floor in building range but skipped by the car)."""
        data = example()
        e2(data)["initial_floor"] = 5
        self.assertEqual(paths_of(data), ["building.elevators[1].initial_floor"])

    def test_k13_4_boundaries_on_building_and_car(self) -> None:
        """Covers K§13.4: max == min accepted; max < min rejected at both levels."""
        data = example()
        data["building"]["floors"] = {"min": 0, "max": 0}
        data["building"]["metadata"]["lobby_floor"] = 0
        e1(data)["floors"] = {"min": 0, "max": 0}
        data["building"]["elevators"] = [e1(data)]
        self.assertEqual(issues_of(data), [])
        e1(data)["floors"] = {"min": 1, "max": 0}
        self.assertIn("building.elevators[0].floors.max", paths_of(data))

    def test_k13_5_boundaries(self) -> None:
        """Covers K§13.5: min == mean accepted, min > mean rejected, min 0 accepted."""
        data = example()
        e1(data)["boarding_time_s"] = {"mean": 1.2, "std": 0, "min": 1.2}
        e2(data)["boarding_time_s"] = {"mean": 1.0, "std": 0.2, "min": 0}
        self.assertEqual(issues_of(data), [])
        e1(data)["boarding_time_s"]["min"] = 1.3
        self.assertEqual(paths_of(data), ["building.elevators[0].boarding_time_s.min"])

    def test_k13_6_request_message_and_csv(self) -> None:
        """Covers K§13.6 (src != dst; one car serves both) on messages and on requests.csv."""
        config = split_config()
        validator = MessageValidator()
        self.assertEqual(validator.request({"request_id": "R1", "time_s": 0, "src": 5, "dst": 0}, config), [])
        self.assertEqual(validator.request({"request_id": "R1", "time_s": 0, "src": 0, "dst": 15}, config), [])
        self.assertNotEqual(validator.request({"request_id": "R1", "time_s": 0, "src": 5, "dst": 15}, config), [])
        self.assertNotEqual(validator.request({"request_id": "R1", "time_s": 0, "src": 3, "dst": 3}, config), [])
        self.assertNotEqual(validator.request({"request_id": "R1", "time_s": 0, "src": 0, "dst": 99}, config), [])

    def test_k13_7_lobby_inside_building_but_served_by_no_car_is_valid(self) -> None:
        """Covers K§13.7 (only "is a building floor" is required)."""
        data = example()
        data["building"]["metadata"]["lobby_floor"] = 5  # E2 skips 5, E1 serves it
        self.assertEqual(issues_of(data), [])
        data["building"]["metadata"]["lobby_floor"] = 21
        self.assertEqual(paths_of(data), ["building.metadata.lobby_floor"])
        data["building"]["metadata"]["lobby_floor"] = -3
        self.assertEqual(paths_of(data), ["building.metadata.lobby_floor"])

    def test_k13_8_response_rules(self) -> None:
        """Covers K§13.8 (car serves src and dst), design 5.2 MessageValidator.response."""
        validator = MessageValidator()
        req = Request("R1", 0, 5, 12)  # E2 serves 12, not 5
        self.assertEqual(validator.response({"request_id": "R1", "elevator_id": "E1"}, req, EXAMPLE_CONFIG), [])
        self.assertNotEqual(validator.response({"request_id": "R1", "elevator_id": "E2"}, req, EXAMPLE_CONFIG), [])
        self.assertNotEqual(validator.response({"request_id": "R1", "elevator_id": "e1"}, req, EXAMPLE_CONFIG), [])
        self.assertNotEqual(validator.response({"request_id": "R2", "elevator_id": "E1"}, req, EXAMPLE_CONFIG), [])
        self.assertNotEqual(validator.response({"request_id": "R1", "elevator_id": True}, req, EXAMPLE_CONFIG), [])
        self.assertNotEqual(validator.response(["R1", "E1"], req, EXAMPLE_CONFIG), [])


class LimitsTest(unittest.TestCase):
    """Covers D16 (rounding limit), D18 (capacity), design 2.1 / C9 (span and car count)."""

    def test_d16_speed_and_acceleration_rounding_boundary(self) -> None:
        """Covers D16: 0.0005 rounds to 1 milli (accepted); 0.00049 rounds to 0 (rejected)."""
        data = example()
        e1(data)["max_speed_floors_per_s"] = 0.0005
        e1(data)["acceleration_floors_per_s2"] = 0.001
        self.assertEqual(issues_of(data), [])
        config = ConfigValidator().build(data)
        self.assertEqual(config.elevators[0].speed_milli, 1)
        self.assertEqual(config.elevators[0].accel_milli, 1)
        e1(data)["max_speed_floors_per_s"] = 0.00049
        e1(data)["acceleration_floors_per_s2"] = 0.0001
        self.assertEqual(
            paths_of(data),
            ["building.elevators[0].max_speed_floors_per_s", "building.elevators[0].acceleration_floors_per_s2"],
        )

    def test_d18_capacity_boundaries(self) -> None:
        """Covers D18: capacity = min(max_persons, floor(max_weight_kg / 75)); < 1 rejected."""
        self.assertEqual(effective_capacity(13, 1000), 13)
        self.assertEqual(effective_capacity(20, 1600), 20)
        self.assertEqual(effective_capacity(30, 1600), 21)
        self.assertEqual(effective_capacity(1, 10_000), 1)
        self.assertEqual(effective_capacity(5, 149.99), 1)
        data = example()
        e1(data)["max_weight_kg"] = 75
        self.assertEqual(issues_of(data), [])
        self.assertEqual(ConfigValidator().build(data).elevators[0].capacity, 1)
        e1(data)["max_weight_kg"] = 74.99
        self.assertEqual(paths_of(data), ["building.elevators[0].max_weight_kg"])

    def test_d18_no_duplicate_capacity_issue_when_persons_invalid(self) -> None:
        """Covers D25 (one issue per error): max_persons 0 gives one issue, not a second D18 one."""
        data = example()
        e1(data)["max_persons"] = 0
        self.assertEqual(paths_of(data), ["building.elevators[0].max_persons"])

    def test_c9_span_boundaries_both_forms(self) -> None:
        """Covers design 2.1 / C9: span 200 accepted, 201 rejected (range and list forms)."""
        data = example()
        data["building"]["floors"] = {"min": -2, "max": 198}
        self.assertEqual(issues_of(data), [])
        data["building"]["floors"] = [-2, 199]
        e1(data)["floors"] = [-2, 0]
        e2(data)["floors"] = [0, 10]
        e2(data)["initial_floor"] = 10
        issues = issues_of(data)
        self.assertIn("building.floors", [i.path for i in issues])

    def test_c9_sixteen_cars_ok_seventeen_rejected(self) -> None:
        """Covers design 2.1 / C9 (at most 16 elevators)."""
        data = example()
        data["building"]["elevators"] = [dict(copy.deepcopy(e1(data)), id=f"E{i}") for i in range(16)]
        self.assertEqual(issues_of(data), [])
        data["building"]["elevators"].append(dict(copy.deepcopy(e1(data)), id="E16"))
        self.assertEqual(paths_of(data), ["building.elevators"])


# ------------------------------------------------------------------------------------------------
# Domain (T2)
# ------------------------------------------------------------------------------------------------


class DomainExtraTest(unittest.TestCase):
    """Covers design 5.1, D16 rounding, D19 lobby rule."""

    def test_to_ms_rounding_rule(self) -> None:
        """Covers D16: floor(x * 1000 + 0.5), half rounds up, inputs like 3.10 exact."""
        self.assertEqual(to_ms(0.0005), 1)
        self.assertEqual(to_ms(0.0004), 0)
        self.assertEqual(to_ms(1.2), 1200)
        self.assertEqual(to_ms(22.217), 22217)
        self.assertEqual(to_ms(0), 0)
        self.assertEqual(to_ms(600), 600_000)

    def test_format_ms_edges(self) -> None:
        """Covers D24 (3 decimals), design 5.1."""
        self.assertEqual(format_ms(0), "0.000")
        self.assertEqual(format_ms(1000), "1.000")
        self.assertEqual(format_ms(3100), "3.100")
        self.assertEqual(format_ms(600_000), "600.000")
        with self.assertRaises(ValueError):
            format_ms(-1)

    def test_floorset_contains_and_span(self) -> None:
        """Covers design 5.1 FloorSet, K§3 list form with a gap."""
        floors = FloorSet.from_wire([10, 0, 11])
        self.assertEqual(floors.floors, (0, 10, 11))
        self.assertTrue(floors.contains(10))
        self.assertFalse(floors.contains(5))
        self.assertFalse(floors.contains(12))
        self.assertFalse(floors.contains(-1))
        self.assertEqual(floors.span(), 11)

    def test_lobby_default_lowest_floor_when_zero_absent(self) -> None:
        """Covers D19 lobby rule (no lobby_floor and 0 not a floor -> lowest floor)."""
        data = example()
        del data["building"]["metadata"]
        data["building"]["floors"] = {"min": 3, "max": 9}
        e1(data)["floors"] = {"min": 3, "max": 9}
        e1(data)["initial_floor"] = 3
        data["building"]["elevators"] = [e1(data)]
        self.assertEqual(ConfigValidator().build(data).lobby_floor, 3)
        data["building"]["floors"] = {"min": -3, "max": 9}
        self.assertEqual(ConfigValidator().build(data).lobby_floor, 0)

    def test_with_seed_does_not_mutate_original(self) -> None:
        """Covers design 5.1 with_seed, D20 (experiment seeds replace the file seed in memory)."""
        config = ConfigValidator().build(example())
        other = config.with_seed(7)
        self.assertEqual(config.seed, 42)
        self.assertEqual(config.raw["seed"], 42)
        self.assertEqual(other.seed, 7)
        self.assertEqual(other.raw["seed"], 7)

    def test_raw_is_a_private_copy(self) -> None:
        """Covers design 5.1 (raw is a deep copy; later edits of the input do not leak)."""
        data = example()
        config = ConfigValidator().build(data)
        data["building"]["name"] = "changed"
        self.assertEqual(config.raw["building"]["name"], "Ariel Tower")


# ------------------------------------------------------------------------------------------------
# requests.csv (T4): CSV edge cases, retry IDs, ordering, unservable trips
# ------------------------------------------------------------------------------------------------


class RequestsCsvEdgeTest(TempDir):
    """Covers K§11, R57-R59, D8 (reserved retry IDs), D24 (ties), D25 (whole file rejected)."""

    def read(self, body: bytes, config: BuildingConfig = EXAMPLE_CONFIG, header: bytes = HEADER) -> list[Request]:
        return RequestsCsvReader().read(self.write("r.csv", header + body), config)

    def assert_rejected(self, body: bytes, *fragments: str, config: BuildingConfig = EXAMPLE_CONFIG) -> InvalidInputError:
        with self.assertRaises(InvalidInputError) as ctx:
            self.read(body, config)
        text = str(ctx.exception)
        for fragment in fragments:
            self.assertIn(fragment, text)
        return ctx.exception

    def test_crlf_line_endings_accepted(self) -> None:
        """Covers K§11 (RFC 4180 CSV uses CRLF; the contract does not forbid it)."""
        path = self.write("r.csv", b"request_id,time_s,src,dst\r\nR1,3.10,0,7\r\nR2,9.85,0,12\r\n")
        self.assertEqual(
            RequestsCsvReader().read(path, EXAMPLE_CONFIG),
            [Request("R1", 3100, 0, 7), Request("R2", 9850, 0, 12)],
        )

    def test_quoted_cells_and_header_accepted(self) -> None:
        """Covers K§11 (standard CSV quoting is still the same cell value)."""
        requests = self.read(b'"R1","3.10","0","7"\n', header=b'"request_id","time_s","src","dst"\n')
        self.assertEqual(requests, [Request("R1", 3100, 0, 7)])

    def test_documents_utf8_bom_is_rejected_as_wrong_header(self) -> None:
        """Covers K§11 "UTF-8". Ambiguity: Excel writes UTF-8 with BOM; ours rejects at line 1."""
        with self.assertRaises(InvalidInputError) as ctx:
            self.read(b"R1,3.10,0,7\n", header=b"\xef\xbb\xbf" + HEADER)
        self.assertEqual(ctx.exception.issues[0].path, "line 1")

    def test_documents_trailing_blank_line_is_rejected(self) -> None:
        """Covers D25. Ambiguity: an empty last line is rejected as a row with 0 cells."""
        self.assert_rejected(b"R1,3.10,0,7\n\n", "line 3", "got 0")

    def test_documents_multiline_quoted_id_is_accepted(self) -> None:
        """Covers K§9 (request_id is any non-empty string). Ambiguity: a newline inside an ID is accepted."""
        requests = self.read(b'"R\n1",3.10,0,7\nR2,4,0,7\n')
        self.assertEqual([r.request_id for r in requests], ["R\n1", "R2"])

    def test_header_only_gives_zero_requests(self) -> None:
        """Covers K§11 (a header and no rows is a valid, empty requests file)."""
        self.assertEqual(self.read(b""), [])

    def test_unclosed_quote_rejected(self) -> None:
        """Covers D25 (malformed CSV row rejected, not crashed)."""
        self.assert_rejected(b'"R1,3.10,0,7\n', "line 2")

    def test_huge_cell_is_invalid_input_not_a_crash(self) -> None:
        """Covers D25 / design 11 (bad file -> InvalidInputError, exit 2).

        A cell longer than csv.field_size_limit() (131072) currently raises _csv.Error (BUG, see report).
        """
        with self.assertRaises(InvalidInputError):
            self.read(b"R" * 200_000 + b",3.10,0,7\n")

    def test_whitespace_comma_decimal_exponent_and_sign_rejected(self) -> None:
        """Covers K§11 (decimal point '.', plain numbers), D25 (text in numeric fields)."""
        self.assert_rejected(b"R1, 3.10,0,7\n", "line 2")
        self.assert_rejected(b'R1,"3,10",0,7\n', "line 2")
        self.assert_rejected(b"R1,3e0,0,7\n", "line 2")
        self.assert_rejected(b"R1,3.10,0,+7\n", "line 2")
        self.assert_rejected(b"R1,3.10,0,7.0\n", "line 2")
        self.assert_rejected(b"R1,.5,0,7\n", "line 2")
        self.assert_rejected(b"R1,-0.5,0,7\n", "line 2")
        self.assert_rejected(b"R1,inf,0,7\n", "line 2")

    def test_negative_floors_and_minus_zero(self) -> None:
        """Covers K§2 (negative floors), K§11 integer cells."""
        self.assertEqual(self.read(b"R1,0,-2,-0\n"), [Request("R1", 0, -2, 0)])

    def test_unservable_trip_with_existing_floors(self) -> None:
        """Covers K§13.6 in requests.csv: both floors exist, no common car."""
        self.assert_rejected(b"R1,1,5,15\n", "line 2", "K§13.6", config=split_config())
        self.assertEqual(self.read(b"R1,1,5,0\nR2,2,0,15\n", split_config()), [Request("R1", 1000, 5, 0), Request("R2", 2000, 0, 15)])

    def test_floor_outside_building_rejected(self) -> None:
        """Covers K§13.6 (no car stops at a non-existent floor)."""
        self.assert_rejected(b"R1,1,0,21\n", "line 2")
        self.assert_rejected(b"R1,1,-3,0\n", "line 2")

    def test_retry_ids_reserved(self) -> None:
        """Covers design 2.11 / D8: IDs matching -retry\\d+$ are rejected in input files."""
        for request_id in (b"R1-retry1", b"R1-retry12", b"R-retry0", b"A-B-retry3"):
            with self.subTest(request_id=request_id):
                self.assert_rejected(request_id + b",1,0,7\n", "line 2", "retry")

    def test_retry_like_ids_that_do_not_match_are_accepted(self) -> None:
        """Covers design 2.11 (pattern is exactly -retry\\d+ at the end, case-sensitive)."""
        ids = [b"R1-RETRY1", b"R1-retry", b"R1-retry1x", b"retry1", b"R1retry1"]
        body = b"".join(rid + b"," + str(i).encode() + b",0,7\n" for i, rid in enumerate(ids, 1))
        self.assertEqual([r.request_id for r in self.read(body)], [rid.decode() for rid in ids])

    def test_ties_in_text_and_numeric_order_and_ms_rounding(self) -> None:
        """Covers D24 (equal times accepted in any order, file order kept), D16 (times rounded to ms)."""
        requests = self.read(b"R10,5,0,7\nR9,5.000,0,8\nR2,5.0004,0,9\n")
        self.assertEqual([r.request_id for r in requests], ["R10", "R9", "R2"])
        self.assertEqual({r.time_ms for r in requests}, {5000})

    def test_every_bad_row_listed_and_order_checked_across_bad_rows(self) -> None:
        """Covers D25 (all errors listed), R59 (decreasing time detected even next to a bad row)."""
        error = self.assert_rejected(
            b"R1,5,0,7\n"      # line 2 ok
            b"R2,4,0,0\n"      # line 3: src == dst AND earlier than line 2
            b"R1,6,0,7\n"      # line 4: duplicate id
            b"R4,x,0,7\n"      # line 5: bad time
            b"R5,3,0,7\n"      # line 6: earlier than line 4 (6 s)
            b",7,0,7\n"        # line 7: empty id
            b"R7,8,0\n"        # line 8: 3 cells
        )
        lines = sorted({i.path for i in error.issues})
        self.assertEqual(lines, ["line 3", "line 4", "line 5", "line 6", "line 7", "line 8"])
        line3 = [i.message for i in error.issues if i.path == "line 3"]
        self.assertEqual(len(line3), 2)

    def test_non_utf8_file_rejected(self) -> None:
        """Covers K§11 (UTF-8), D25."""
        with self.assertRaises(InvalidInputError):
            self.read("R\xe91,1,0,7\n".encode("latin-1"))

    def test_writer_reader_round_trip_with_negative_floors_and_ties(self) -> None:
        """Covers R57-R59, D24 (3 decimals), byte-exact writer."""
        requests = [Request("R1", 0, -2, 20), Request("R2", 5, 20, -2), Request("R3", 5, 0, 7)]
        path = self.dir / "w.csv"
        RequestsCsvWriter().write(path, requests)
        self.assertEqual(path.read_bytes(), HEADER + b"R1,0.000,-2,20\nR2,0.005,20,-2\nR3,0.005,0,7\n")
        self.assertEqual(RequestsCsvReader().read(path, EXAMPLE_CONFIG), requests)


class OutputCsvEdgeTest(TempDir):
    """Covers K§12, R60, D24 on the output reader."""

    HEADER = b"request_id,time_s,src,dst,elevator_id,event,floor\n"

    def test_crlf_and_contract_example(self) -> None:
        """Covers K§12 example with CRLF line endings."""
        body = b"R1,3.10,0,7,E1,ASSIGN,0\r\nR1,5.10,0,7,E1,PICKUP,0\r\nR1,22.22,0,7,E1,DROPOFF,7\r\n"
        rows = OutputCsvReader().read(self.write("o.csv", self.HEADER.replace(b"\n", b"\r\n") + body))
        self.assertEqual([(r.event, r.time_ms) for r in rows], [("ASSIGN", 3100), ("PICKUP", 5100), ("DROPOFF", 22220)])

    def test_event_is_case_sensitive(self) -> None:
        """Covers K§12 / schema enum (ASSIGN, PICKUP, DROPOFF only)."""
        with self.assertRaises(InvalidInputError):
            OutputCsvReader().read(self.write("o.csv", self.HEADER + b"R1,3.10,0,7,E1,assign,0\n"))


# ------------------------------------------------------------------------------------------------
# Messages (T4)
# ------------------------------------------------------------------------------------------------


class MessageValidatorExtraTest(unittest.TestCase):
    """Covers K§8-K§10, D25 on in-memory messages."""

    def test_request_nan_and_bool_time(self) -> None:
        """Covers D25 (NaN and true are not numbers) on Request.time_s."""
        validator = MessageValidator()
        for bad in (float("nan"), float("inf"), True, "3.1", None, -0.001):
            with self.subTest(value=bad):
                self.assertNotEqual(
                    validator.request({"request_id": "R1", "time_s": bad, "src": 0, "dst": 7}, EXAMPLE_CONFIG), []
                )

    def test_request_integral_float_floors_accepted(self) -> None:
        """Covers design 5.2 (3.0 is an integer) on Request.src/dst."""
        data = {"request_id": "R1", "time_s": 0, "src": 0.0, "dst": 7.0}
        self.assertEqual(MessageValidator().request(data, EXAMPLE_CONFIG), [])
        self.assertEqual(Request.from_wire(data), Request("R1", 0, 0, 7))

    def test_state_queue_and_optional_sensors(self) -> None:
        """Covers K§8 (queue of integers, optional persons >= 0 and load_kg >= 0)."""
        validator = MessageValidator()
        ok = {"elevator_id": "E2", "time_s": 1.5, "floor": 5, "queue": [10, 0], "persons": 0, "load_kg": 0.0}
        self.assertEqual(validator.state(ok, EXAMPLE_CONFIG), [])
        bad = dict(ok, queue=[10, 5], persons=1.5, load_kg=True)
        paths = [i.path for i in validator.state(bad, EXAMPLE_CONFIG)]
        self.assertEqual(sorted(paths), ["load_kg", "persons", "queue[1]"])


# ------------------------------------------------------------------------------------------------
# traffic.json (T4)
# ------------------------------------------------------------------------------------------------


class TrafficExtraTest(TempDir):
    """Covers D19, design 5.2 load_traffic (keys optional, bounds), D25."""

    def load(self, text: str) -> TrafficSettings:
        return load_traffic(self.write("t.json", text.encode("utf-8")))

    def test_num_requests_bounds_and_integral_float(self) -> None:
        """Covers design 5.2 (num_requests in 1..100000), 3.0 accepted as integer."""
        self.assertEqual(self.load('{"num_requests": 1}').num_requests, 1)
        self.assertEqual(self.load('{"num_requests": 100000}').num_requests, 100000)
        self.assertEqual(self.load('{"num_requests": 3.0}').num_requests, 3)
        for bad in ("0", "100001", "2.5", "true", '"5"', "-1"):
            with self.subTest(value=bad):
                with self.assertRaises(InvalidInputError):
                    self.load('{"num_requests": %s}' % bad)

    def test_duration_bounds(self) -> None:
        """Covers design 5.2 (duration_s > 0), D25."""
        self.assertEqual(self.load('{"duration_s": 0.001}').duration_s, 0.001)
        for bad in ("0", "-1", "true", '"600"', "NaN", "Infinity"):
            with self.subTest(value=bad):
                with self.assertRaises(InvalidInputError):
                    self.load('{"duration_s": %s}' % bad)

    def test_every_error_listed(self) -> None:
        """Covers D25 (all errors of the file at once)."""
        with self.assertRaises(InvalidInputError) as ctx:
            self.load('{"profile": "rush", "duration_s": 0, "num_requests": 0, "seed": 1}')
        self.assertEqual(len(ctx.exception.issues), 4)

    def test_non_object_roots(self) -> None:
        """Covers design 5.2 (the file is an object)."""
        for text in ("[]", "null", '"up_peak"', "5"):
            with self.subTest(text=text):
                with self.assertRaises(InvalidInputError):
                    self.load(text)

    def test_non_utf8_traffic_file_is_invalid_input(self) -> None:
        """Covers D25 / design 11 (bad file -> InvalidInputError, exit 2).

        Currently raises UnicodeDecodeError (BUG, see report; load_config handles this case).
        """
        path = self.write("t.json", b'{"profile": "\xe9"}')
        with self.assertRaises(InvalidInputError):
            load_traffic(path)


# ------------------------------------------------------------------------------------------------
# Generator (T5)
# ------------------------------------------------------------------------------------------------


def generate(config: BuildingConfig, **traffic: object) -> list[Request]:
    return RequestGenerator(config, TrafficSettings(**traffic)).generate()


def classify(requests: list[Request], lobby: int) -> tuple[int, int, int]:
    from_lobby = sum(1 for r in requests if r.src == lobby)
    to_lobby = sum(1 for r in requests if r.dst == lobby)
    return from_lobby, to_lobby, len(requests) - from_lobby - to_lobby


class GeneratorExtraTest(TempDir):
    """Covers design 2.13, D19, R15, R16, R59."""

    def test_plus_one_ms_tie_break_on_a_one_ms_window(self) -> None:
        """Covers D19 (equal times avoided by +1 ms): 6 draws in [0, 1 ms] become t0..t0+5."""
        requests = generate(EXAMPLE_CONFIG, duration_s=0.001, num_requests=6)
        times = [r.time_ms for r in requests]
        self.assertIn(times[0], (0, 1))
        self.assertEqual(times, list(range(times[0], times[0] + 6)))
        self.assertEqual([r.request_id for r in requests], [f"R{i}" for i in range(1, 7)])

    def test_times_within_duration_when_not_crowded(self) -> None:
        """Covers design 2.13 (uniform draws in [0, duration_s])."""
        requests = generate(EXAMPLE_CONFIG, duration_s=600, num_requests=200)
        self.assertTrue(all(0 <= r.time_ms <= 600_000 for r in requests))
        self.assertTrue(all(a.time_ms < b.time_ms for a, b in zip(requests, requests[1:])))

    def test_single_request(self) -> None:
        """Covers design 2.13 boundary N = 1."""
        requests = generate(EXAMPLE_CONFIG, num_requests=1)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].request_id, "R1")

    def test_integral_float_seed_gives_same_requests_as_integer_seed(self) -> None:
        """Covers D20/design 2.13 (stream named from the integer seed), design 5.2 (3.0 integer)."""
        data = example()
        data["seed"] = 3.0
        a = generate(ConfigValidator().build(data), num_requests=30)
        b = generate(EXAMPLE_CONFIG.with_seed(3), num_requests=30)
        self.assertEqual(a, b)

    def test_profile_shares_with_non_zero_lobby(self) -> None:
        """Covers D19 shares 90/0/10, 0/90/10, 45/45/10, 0/0/100 (±2 %) with lobby_floor = 5."""
        data = example()
        data["building"]["metadata"]["lobby_floor"] = 5  # served by E1 only
        config = ConfigValidator().build(data)
        n = 10_000
        expected = {
            "up_peak": (0.90, 0.0, 0.10),
            "down_peak": (0.0, 0.90, 0.10),
            "lunch": (0.45, 0.45, 0.10),
            "interfloor": (0.0, 0.0, 1.0),
        }
        for profile, shares in expected.items():
            with self.subTest(profile=profile):
                requests = generate(config, profile=profile, num_requests=n)
                counts = classify(requests, 5)
                for got, want in zip(counts, shares):
                    self.assertAlmostEqual(got / n, want, delta=0.02)
                if profile == "interfloor":
                    self.assertTrue(all(r.src != 5 and r.dst != 5 for r in requests))

    def test_generated_trips_are_valid_on_a_split_building(self) -> None:
        """Covers D19 ("only trips that some car can serve"), K§13.6, for every profile."""
        config = split_config()
        for profile in ("up_peak", "down_peak", "lunch", "interfloor"):
            with self.subTest(profile=profile):
                for r in generate(config, profile=profile, num_requests=2000):
                    self.assertNotEqual(r.src, r.dst)
                    self.assertTrue(config.servable(r.src, r.dst), r)

    def test_other_trips_cover_cross_car_pairs_never(self) -> None:
        """Covers design 2.13 other_list: (5, 15) is unservable in the split building and never drawn."""
        requests = generate(split_config(), profile="interfloor", num_requests=5000)
        def crosses(s: int, d: int) -> bool:
            return (1 <= s <= 9 and d >= 10) or (s >= 10 and 1 <= d <= 9)

        self.assertFalse(any(crosses(r.src, r.dst) for r in requests))

    def test_empty_needed_lists(self) -> None:
        """Covers design 2.13 ("A needed list that is empty -> InvalidInputError")."""
        data = example()
        data["building"]["floors"] = {"min": 0, "max": 1}
        data["building"]["metadata"] = {"lobby_floor": 0}
        e1(data)["floors"] = {"min": 0, "max": 1}
        data["building"]["elevators"] = [e1(data)]
        two_floors = ConfigValidator().build(data)
        with self.assertRaises(InvalidInputError):
            generate(two_floors, profile="interfloor")
        for profile in ("up_peak", "down_peak", "lunch"):
            # 10 % of "other" trips are needed and impossible with only two floors.
            with self.subTest(profile=profile):
                with self.assertRaises(InvalidInputError):
                    generate(two_floors, profile=profile)

    def test_lobby_served_by_no_car(self) -> None:
        """Covers design 2.13: lobby_floor valid (K§13.7) but unserved -> lobby trips impossible."""
        data = example()
        data["building"]["floors"] = {"min": 0, "max": 10}
        data["building"]["metadata"] = {"lobby_floor": 0}
        e1(data)["floors"] = {"min": 1, "max": 10}
        e1(data)["initial_floor"] = 1
        data["building"]["elevators"] = [e1(data)]
        config = ConfigValidator().build(data)
        with self.assertRaises(InvalidInputError) as ctx:
            generate(config, profile="lunch")
        self.assertEqual(len(ctx.exception.issues), 2)  # from-lobby and to-lobby lists
        self.assertEqual(len(generate(config, profile="interfloor", num_requests=10)), 10)

    def test_generator_output_round_trips_through_csv(self) -> None:
        """Covers R15, R57-R59 (generator file readable by the simulator's reader)."""
        requests = generate(split_config(), profile="lunch", num_requests=500)
        path = self.dir / "g.csv"
        RequestsCsvWriter().write(path, requests)
        self.assertEqual(RequestsCsvReader().read(path, split_config()), requests)


if __name__ == "__main__":
    unittest.main()
