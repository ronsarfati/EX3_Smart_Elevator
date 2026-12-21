"""T17: the C++ codec rejects exactly what Python rejects, at the same paths (D25, K§2, K§13, D16, D18, C9).

For each invalid configuration or message, the list of issue paths of the Python validator
(``ConfigValidator``, ``MessageValidator``) must equal the list of paths in the C++ errors (the text
before ": "). Messages may be worded slightly differently; the rejected fields may not. Syntax errors
(``loads_strict``) are compared as "both reject".
"""

from __future__ import annotations

import copy
import json
import unittest
from typing import Any, Callable

from elevator.domain.config import BuildingConfig
from elevator.errors import InvalidInputError
from elevator.files.config_validator import ConfigValidator
from elevator.files.message_validator import MessageValidator
from elevator.files.strict_json import loads_strict
from tests.equivalence.cpp_support import CppTestCase, example_raw

Raw = dict[str, Any]


def car(raw: Raw, index: int = 0) -> Raw:
    return raw["building"]["elevators"][index]


def config_mutations() -> dict[str, Callable[[Raw], Any]]:
    """Each function changes a fresh copy of the example config in place, or returns a replacement value."""
    return {
        "root not an object": lambda r: [r],
        "extra key at root": lambda r: r.update(extra=1),
        "extra key in building": lambda r: r["building"].update(color="red"),
        "extra key in metadata": lambda r: r["building"]["metadata"].update(owner="x"),
        "extra key in elevator": lambda r: car(r).update(speed=1),
        "extra key in boarding": lambda r: car(r)["boarding_time_s"].update(max=3),
        "extra key in floor range": lambda r: r["building"]["floors"].update(step=1),
        "missing seed": lambda r: r.pop("seed"),
        "missing building": lambda r: r.pop("building"),
        "missing name, floors and elevators": lambda r: [r["building"].pop(k) for k in ("name", "floors", "elevators")],
        "missing every elevator key": lambda r: r["building"].update(elevators=[{}]),
        "missing boarding keys": lambda r: car(r).update(boarding_time_s={}),
        "missing range max": lambda r: r["building"]["floors"].pop("max"),
        "seed as text": lambda r: r.update(seed="42"),
        "seed true": lambda r: r.update(seed=True),
        "seed 1.5": lambda r: r.update(seed=1.5),
        "seed null": lambda r: r.update(seed=None),
        "name empty": lambda r: r["building"].update(name=""),
        "name a number": lambda r: r["building"].update(name=5),
        "address a number": lambda r: r["building"].update(address=3),
        "floors a string": lambda r: r["building"].update(floors="all"),
        "metadata a list": lambda r: r["building"].update(metadata=[]),
        "elevators an object": lambda r: r["building"].update(elevators={}),
        "no elevator": lambda r: r["building"].update(elevators=[]),
        "elevator not an object": lambda r: r["building"].update(elevators=[1, car(r)]),
        "17 elevators (C9)": lambda r: r["building"].update(
            elevators=[dict(copy.deepcopy(car(r)), id=f"C{i}") for i in range(17)]),
        "duplicate ids (K§13.1)": lambda r: car(r, 1).update(id="E1"),
        "empty id": lambda r: car(r).update(id=""),
        "floors outside building (K§13.2)": lambda r: car(r, 1).update(floors=[0, 21, 22]),
        "initial floor not served (K§13.3)": lambda r: car(r, 1).update(initial_floor=5),
        "initial floor 5.5": lambda r: car(r).update(initial_floor=5.5),
        "range max < min (K§13.4)": lambda r: car(r).update(floors={"min": 3, "max": 1}),
        "boarding min > mean (K§13.5)": lambda r: car(r)["boarding_time_s"].update(min=2.0),
        "lobby not a floor (K§13.7)": lambda r: r["building"]["metadata"].update(lobby_floor=99),
        "building type unknown": lambda r: r["building"]["metadata"].update(building_type="castle"),
        "occupants negative": lambda r: r["building"]["metadata"].update(occupants=-1),
        "timezone a number": lambda r: r["building"]["metadata"].update(timezone=5),
        "notes a list": lambda r: r["building"]["metadata"].update(notes=[]),
        "speed 0.0004 rounds to 0 (D16)": lambda r: car(r).update(max_speed_floors_per_s=0.0004),
        "acceleration 0.0004 rounds to 0 (D16)": lambda r: car(r).update(acceleration_floors_per_s2=0.0004),
        "speed 0": lambda r: car(r).update(max_speed_floors_per_s=0),
        "speed true": lambda r: car(r).update(max_speed_floors_per_s=True),
        "capacity 0: max_weight 50 (D18)": lambda r: car(r).update(max_weight_kg=50),
        "max_weight 0": lambda r: car(r).update(max_weight_kg=0),
        "max_persons 0": lambda r: car(r).update(max_persons=0),
        "max_persons 2.5": lambda r: car(r).update(max_persons=2.5),
        "door_open negative": lambda r: car(r).update(door_open_s=-0.1),
        "door_close as text": lambda r: car(r).update(door_close_s="2"),
        "boarding mean 0": lambda r: car(r)["boarding_time_s"].update(mean=0),
        "boarding std negative": lambda r: car(r)["boarding_time_s"].update(std=-1),
        "span 201 (C9)": lambda r: r["building"].update(floors={"min": 0, "max": 201}),
        "huge range not expanded (C9)": lambda r: r["building"].update(floors={"min": -10**9, "max": 10**9}),
        "empty floor list": lambda r: car(r, 1).update(floors=[]),
        "duplicate floor": lambda r: car(r, 1).update(floors=[0, 10, 10]),
        "floor list item text": lambda r: car(r, 1).update(floors=[0, "10"]),
        "floor list item 1.5": lambda r: car(r, 1).update(floors=[0, 1.5]),
        "floor list span 201 (C9)": lambda r: car(r, 1).update(floors=[0, 201]),
        "three errors at once": lambda r: (r.update(seed="x"), car(r).update(max_persons=0), car(r, 1).update(id="")),
    }


VALID_CONFIG_VARIANTS: dict[str, Callable[[Raw], Any]] = {
    "contract example": lambda r: None,
    "integral floats are integers": lambda r: (r.update(seed=42.0), car(r).update(initial_floor=0.0, max_persons=13.0)),
    "integers where numbers are expected": lambda r: car(r).update(door_open_s=2, max_speed_floors_per_s=1),
    "no metadata and no address": lambda r: (r["building"].pop("metadata"), r["building"].pop("address")),
    "16 elevators (C9 limit)": lambda r: r["building"].update(
        elevators=[dict(copy.deepcopy(car(r)), id=f"C{i}") for i in range(16)]),
}

# Texts that are not strict JSON (loads_strict must reject them); each replaces the config object.
INVALID_JSON_TEXTS = {
    "duplicate key": '{"seed": 1, "seed": 2}',
    "nested duplicate key": '{"seed": 1, "building": {"name": "a", "name": "b"}}',
    "NaN": '{"seed": NaN}',
    "Infinity": '{"seed": Infinity}',
    "minus Infinity": '{"seed": -Infinity}',
    "number too large": '{"seed": 1e400}',
    "single quotes": "{'seed': 1}",
    "unquoted key": "{seed: 1}",
    "trailing comma in object": '{"seed": 1,}',
    "trailing comma in array": '{"seed": [1,]}',
    "comment": '{"seed": 1 /* c */}',
    "leading zero": '{"seed": 01}',
    "leading dot": '{"seed": .5}',
    "trailing dot": '{"seed": 1.}',
    "hexadecimal": '{"seed": 0x10}',
    "plus sign": '{"seed": +1}',
    "invalid escape": '{"seed": "\\x41"}',
    "bad unicode escape": '{"seed": "\\u12G4"}',
    "unterminated string": '{"seed": "abc}',
    "raw tab in a string": '{"seed": "a\tb"}',
    "capitalised literal": '{"seed": True}',
    "missing value": '{"seed": }',
    "unclosed object": '{"seed": 1',
}


class ConfigValidationParityTest(CppTestCase):
    def cpp_paths(self, config: Any) -> list[str] | None:
        """Issue paths of the C++ codec, or ``None`` when it accepts the configuration."""
        reply = self.process.call({"cmd": "config", "method": "cost", "config": config})
        if reply.get("ok") is True:
            return None
        self.assertIn("errors", reply, reply)
        return [error.split(": ", 1)[0] for error in reply["errors"]]

    @staticmethod
    def python_paths(config: Any) -> list[str] | None:
        issues = ConfigValidator().validate(config)
        return [issue.path for issue in issues] or None

    def test_invalid_configurations_are_rejected_at_the_same_paths(self) -> None:
        for name, mutate in config_mutations().items():
            raw = example_raw()
            replacement = mutate(raw)
            config = replacement if name == "root not an object" else raw
            with self.subTest(case=name):
                python = self.python_paths(config)
                self.assertIsNotNone(python, "the case is not invalid in Python")
                self.assertEqual(self.cpp_paths(config), python)

    def test_valid_variants_are_accepted_by_both(self) -> None:
        for name, mutate in VALID_CONFIG_VARIANTS.items():
            raw = example_raw()
            mutate(raw)
            with self.subTest(case=name):
                self.assertIsNone(self.python_paths(raw))
                self.assertIsNone(self.cpp_paths(raw))

    def test_text_that_is_not_strict_json_is_rejected_by_both(self) -> None:
        for name, text in INVALID_JSON_TEXTS.items():
            with self.subTest(case=name):
                with self.assertRaises(InvalidInputError):
                    loads_strict(text, "case")
                line = '{"cmd":"config","method":"cost","config":' + text + "}"
                reply = self.process.call_line(line)
                self.assertIs(reply.get("ok"), False, reply)
                self.assertIn("invalid JSON", reply["errors"][0])

    def test_strict_json_edge_cases_accepted_by_both(self) -> None:
        raw = example_raw()
        text = json.dumps(raw).replace('"Ariel Tower"', '"Ari\\u00e9l \\ud83d\\ude00 \\/ Tower"')
        text = text.replace('"seed": 42', '"seed": 4.2E1')
        self.assertIsNone(self.python_paths(loads_strict(text, "case")))
        reply = self.process.call_line('{"cmd":"config","method":"cost","config":' + text + "}")
        self.assertIs(reply.get("ok"), True, reply)


def request_cases() -> dict[str, Any]:
    valid = {"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 7}
    return {
        "not an object": [valid],
        "extra key": dict(valid, extra=1),
        "missing dst": {k: v for k, v in valid.items() if k != "dst"},
        "empty request_id": dict(valid, request_id=""),
        "request_id a number": dict(valid, request_id=5),
        "negative time": dict(valid, time_s=-1),
        "time as text": dict(valid, time_s="3"),
        "time true": dict(valid, time_s=True),
        "src 1.5": dict(valid, src=1.5),
        "src == dst (K§13.6)": dict(valid, dst=0),
        "floor outside building (K§13.6)": dict(valid, src=25),
        "only E2 floors but E2 does not serve 5 (K§13.6)": dict(valid, src=-5, dst=5),
        "everything wrong": {"request_id": None, "time_s": None, "src": "a", "dst": None, "x": 1},
    }


def state_cases() -> dict[str, Any]:
    valid = {"elevator_id": "E2", "time_s": 5.0, "floor": 10, "queue": [10, 12], "persons": 1, "load_kg": 75.0}
    return {
        "not an object": "E2",
        "extra key": dict(valid, speed=1.0),
        "missing queue": {k: v for k, v in valid.items() if k != "queue"},
        "unknown elevator": dict(valid, elevator_id="E9"),
        "elevator_id a number": dict(valid, elevator_id=2),
        "negative time": dict(valid, time_s=-0.5),
        "floor not a building floor": dict(valid, floor=99),
        "floor 10.5": dict(valid, floor=10.5),
        "queue not a list": dict(valid, queue="10"),
        "queue item 1.5": dict(valid, queue=[10, 1.5]),
        "queue floor not served by E2": dict(valid, queue=[5, 12]),
        "persons negative": dict(valid, persons=-1),
        "persons 1.5": dict(valid, persons=1.5),
        "load_kg negative": dict(valid, load_kg=-3),
        "load_kg as text": dict(valid, load_kg="75"),
        "everything wrong": {"elevator_id": "E9", "time_s": "x", "floor": 99, "queue": [1.5], "persons": True, "y": 0},
    }


class MessageValidationParityTest(CppTestCase):
    def setUp(self) -> None:
        self.raw = example_raw()
        self.config = BuildingConfig.from_wire(self.raw)

    def reconfigure(self) -> None:
        """Fresh C++ core for every message, so an accepted message never changes the next case."""
        self.cpp({"cmd": "config", "method": "cost", "config": self.raw})

    def cpp_paths(self, command: dict) -> list[str] | None:
        self.reconfigure()
        reply = self.process.call(command)
        if reply.get("ok") is True:
            return None
        self.assertIn("errors", reply, reply)
        return [error.split(": ", 1)[0] for error in reply["errors"]]

    def test_invalid_requests_are_rejected_at_the_same_paths(self) -> None:
        for name, message in request_cases().items():
            with self.subTest(case=name):
                python = [issue.path for issue in MessageValidator().request(message, self.config)]
                self.assertTrue(python, "the case is not invalid in Python")
                self.assertEqual(self.cpp_paths({"cmd": "choose", "request": message}), python)

    def test_invalid_states_are_rejected_at_the_same_paths(self) -> None:
        for name, message in state_cases().items():
            with self.subTest(case=name):
                python = [issue.path for issue in MessageValidator().state(message, self.config)]
                self.assertTrue(python, "the case is not invalid in Python")
                self.assertEqual(self.cpp_paths({"cmd": "state", "state": message}), python)

    def test_valid_messages_are_accepted_by_both(self) -> None:
        request = {"request_id": "R1", "time_s": 3, "src": 0.0, "dst": 7}
        state = {"elevator_id": "E1", "time_s": 5.1, "floor": 0, "queue": [0, 7]}
        self.assertEqual(MessageValidator().request(request, self.config), [])
        self.assertEqual(MessageValidator().state(state, self.config), [])
        self.assertIsNone(self.cpp_paths({"cmd": "choose", "request": request}))
        self.assertIsNone(self.cpp_paths({"cmd": "state", "state": state}))


if __name__ == "__main__":
    unittest.main()
