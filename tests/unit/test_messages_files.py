"""T4 acceptance tests: ``MessageValidator`` (K§13.6, K§13.8) and ``MessageLog`` (design 7.4)."""

import json
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from elevator.domain.config import BuildingConfig
from elevator.domain.messages import ElevatorState, Request
from elevator.errors import InvalidInputError
from elevator.files.message_log import MessageLog
from elevator.files.message_validator import MessageValidator
from tests import EXAMPLE_CONFIG

EXAMPLE = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
CONFIG = BuildingConfig.from_wire(EXAMPLE)
R1 = Request("R1", 3100, 0, 7)


class MessageValidatorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.validator = MessageValidator()

    def paths(self, issues: list) -> list[str]:
        return [issue.path for issue in issues]

    def test_valid_request(self) -> None:
        self.assertEqual(self.validator.request({"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 7}, CONFIG), [])

    def test_invalid_requests(self) -> None:
        cases = [
            ({"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 0}, "src"),
            ({"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 25}, "dst"),
            ({"request_id": "", "time_s": 3.1, "src": 0, "dst": 7}, "request_id"),
            ({"request_id": "R1", "time_s": -1, "src": 0, "dst": 7}, "time_s"),
            ({"request_id": "R1", "time_s": True, "src": 0, "dst": 7}, "time_s"),
            ({"request_id": "R1", "time_s": 3.1, "src": "0", "dst": 7}, "src"),
            ({"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 7, "z": 1}, "z"),
            ({"request_id": "R1", "src": 0, "dst": 7}, "time_s"),
        ]
        for data, path in cases:
            with self.subTest(data=data):
                self.assertEqual(self.paths(self.validator.request(data, CONFIG)), [path])

    def test_valid_response(self) -> None:
        self.assertEqual(self.validator.response({"request_id": "R1", "elevator_id": "E1"}, R1, CONFIG), [])

    def test_response_unknown_car(self) -> None:
        issues = self.validator.response({"request_id": "R1", "elevator_id": "E9"}, R1, CONFIG)
        self.assertEqual(self.paths(issues), ["elevator_id"])
        self.assertIn("unknown", issues[0].message)

    def test_response_car_not_serving_dst(self) -> None:
        issues = self.validator.response({"request_id": "R1", "elevator_id": "E2"}, R1, CONFIG)
        self.assertEqual(self.paths(issues), ["elevator_id"])
        self.assertIn("K§13.8", issues[0].message)

    def test_response_other_request_or_extra_key(self) -> None:
        self.assertEqual(
            self.paths(self.validator.response({"request_id": "R2", "elevator_id": "E1"}, R1, CONFIG)), ["request_id"]
        )
        self.assertEqual(
            self.paths(self.validator.response({"request_id": "R1", "elevator_id": "E1", "ok": True}, R1, CONFIG)),
            ["ok"],
        )

    def test_valid_states(self) -> None:
        self.assertEqual(self.validator.state({"elevator_id": "E1", "time_s": 5.1, "floor": 0, "queue": [0, 7]}, CONFIG), [])
        full = {"elevator_id": "E2", "time_s": 0, "floor": 10, "queue": [], "persons": 2, "load_kg": 150}
        self.assertEqual(self.validator.state(full, CONFIG), [])

    def test_invalid_states(self) -> None:
        cases = [
            ({"elevator_id": "E9", "time_s": 5.1, "floor": 0, "queue": []}, ["elevator_id"]),
            ({"elevator_id": "E2", "time_s": 5.1, "floor": 10, "queue": [10, 7]}, ["queue[1]"]),
            ({"elevator_id": "E1", "time_s": 5.1, "floor": 30, "queue": []}, ["floor"]),
            ({"elevator_id": "E1", "time_s": 5.1, "floor": 0, "queue": [1.5]}, ["queue[0]"]),
            ({"elevator_id": "E1", "time_s": 5.1, "floor": 0, "queue": [], "persons": -1}, ["persons"]),
            ({"elevator_id": "E1", "time_s": 5.1, "floor": 0}, ["queue"]),
        ]
        for data, paths in cases:
            with self.subTest(data=data):
                self.assertEqual(self.paths(self.validator.state(data, CONFIG)), paths)


@dataclass(frozen=True)
class FakeDecision:
    """Stand-in for ``Decision`` (task T9): only ``to_wire`` is used by the log."""

    elevator_id: str

    def to_wire(self) -> dict:
        return {"request_id": "R1", "elevator_id": self.elevator_id, "overflow": False, "cars": []}


class MessageLogTest(unittest.TestCase):
    def test_write_then_read_three_line_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "messages.jsonl"
            with MessageLog.open_for_write(path) as log:
                log.write_config("cost", EXAMPLE)
                log.write_request(R1, "E1", FakeDecision("E1"))
                log.write_state(ElevatorState("E1", 5100, 0, (0, 7), 0, 0.0))
            lines = MessageLog.read(path)
            self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 3)
        self.assertEqual([line["type"] for line in lines], ["config", "request", "state"])
        self.assertEqual(lines[0], {"type": "config", "method": "cost", "config": EXAMPLE})
        self.assertEqual(lines[1]["request"], {"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 7})
        self.assertEqual(lines[1]["committed"], "E1")
        self.assertEqual(lines[1]["decision"]["elevator_id"], "E1")
        self.assertEqual(lines[2]["state"]["queue"], [0, 7])

    def test_read_rejects_unknown_line_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "messages.jsonl"
            path.write_text('{"type":"config","method":"cost","config":{}}\n{"type":"oops"}\n', encoding="utf-8")
            with self.assertRaises(InvalidInputError) as ctx:
                MessageLog.read(path)
        self.assertEqual(ctx.exception.issues[0].path, "line 2")


if __name__ == "__main__":
    unittest.main()
