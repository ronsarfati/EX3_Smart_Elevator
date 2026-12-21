"""T18 acceptance: every row of the ESP HTTP API (design 7.2) over real HTTP, served by the fake ESP.

The fake ESP forwards to ``alloc_cli``'s ``HttpRouter``, the code the firmware runs (D29), so these tests
check the C++ router, controller and JSON codec, plus the Python transport and its failure options.
"""

from __future__ import annotations

import http.client
import json
import time
import unittest
from unittest import mock

from elevator.cli import build_parser, main
from tests.link.link_support import EXAMPLE_TEXT, FakeEspCase

R1 = {"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 7}  # golden request of design 2.15: E1
R2 = {"request_id": "R2", "time_s": 4.0, "src": 0, "dst": 12}
STATE_E1 = {"elevator_id": "E1", "time_s": 5.1, "floor": 0, "queue": [0, 7], "persons": 0, "load_kg": 0}


class NotConfiguredTest(FakeEspCase):
    """409 rows: nothing but /config and /status is accepted before the first configuration."""

    def setUp(self) -> None:
        self.start_fake()

    def test_request_and_state_before_config_are_409(self) -> None:
        status, body = self.post("/request", R1)
        self.assertEqual(status, 409)
        self.assertIs(body["ok"], False)
        status, body = self.post("/state", STATE_E1)
        self.assertEqual(status, 409)

    def test_status_before_config(self) -> None:
        body = self.status()
        self.assertIs(body["configured"], False)
        self.assertIsNone(body["last_decision"])


class ConfigTest(FakeEspCase):
    def setUp(self) -> None:
        self.start_fake()

    def test_config_with_method(self) -> None:
        status, body = self.http("POST", "/config?method=nearest", EXAMPLE_TEXT)
        self.assertEqual((status, body), (200, {"ok": True, "method": "nearest", "elevators": 2}))
        self.assertEqual(self.status()["method"], "nearest")

    def test_config_default_method_is_cost(self) -> None:
        status, body = self.http("POST", "/config", EXAMPLE_TEXT)
        self.assertEqual((status, body["method"]), (200, "cost"))

    def test_invalid_config_lists_errors(self) -> None:
        data = json.loads(EXAMPLE_TEXT)
        data["building"]["elevators"][1]["initial_floor"] = 5  # not one of E2's floors
        data["extra"] = 1
        status, body = self.post("/config", data)
        self.assertEqual(status, 400)
        self.assertIs(body["ok"], False)
        self.assertEqual(len(body["errors"]), 2, body["errors"])

    def test_unknown_method_or_query_key_is_400(self) -> None:
        self.assertEqual(self.http("POST", "/config?method=fastest", EXAMPLE_TEXT)[0], 400)
        self.assertEqual(self.http("POST", "/config?methd=cost", EXAMPLE_TEXT)[0], 400)

    def test_config_resets_everything(self) -> None:
        self.configure()
        self.assertEqual(self.post("/request", R1)[0], 200)
        self.configure("round_robin")
        body = self.status()
        self.assertEqual((body["requests"], body["errors"], body["last_decision"]), (0, 0, None))
        # The idempotency map is reset too: R1 is a new request again, at any time.
        self.assertEqual(self.post("/request", dict(R1, time_s=0.5))[0], 200)


class RequestTest(FakeEspCase):
    def setUp(self) -> None:
        self.start_fake()
        self.configure()

    def test_answer_is_exactly_the_contract_response(self) -> None:
        status, body = self.post("/request", R1)
        self.assertEqual(status, 200)
        self.assertEqual(body, {"request_id": "R1", "elevator_id": "E1"})

    def test_duplicate_request_same_answer_not_committed_twice(self) -> None:
        first = self.post("/request", R1)
        # Same message, other spelling of the same time: still the same message (parsed comparison).
        second = self.http("POST", "/request", '{ "request_id": "R1", "time_s": 3.10, "src": 0, "dst": 7 }')
        self.assertEqual(first, second)
        body = self.status()
        self.assertEqual((body["requests"], body["duplicates"]), (1, 1))

    def test_same_id_other_body_is_400(self) -> None:
        self.post("/request", R1)
        status, body = self.post("/request", dict(R1, dst=8))
        self.assertEqual(status, 400)
        self.assertIn("already used", body["error"])
        self.assertEqual(self.status()["requests"], 1)

    def test_invalid_bodies_are_400(self) -> None:
        cases = {
            "not JSON": "{request_id: R1}",
            "src == dst (K§13.6)": json.dumps(dict(R1, dst=0)),
            "unservable trip (K§13.6)": json.dumps(dict(R1, dst=25)),  # 25 is not a floor of any car
            "extra key": json.dumps(dict(R1, weight=80)),
            "true as a number": json.dumps(dict(R1, src=True)),
        }
        for name, text in cases.items():
            with self.subTest(name):
                status, body = self.http("POST", "/request", text)
                self.assertEqual(status, 400, body)
                self.assertIs(body["ok"], False)
        self.assertEqual(self.status()["errors"], len(cases))

    def test_time_earlier_than_last_message_is_400(self) -> None:
        self.post("/request", R2)
        status, body = self.post("/request", R1)  # 3.1 s after 4.0 s
        self.assertEqual(status, 400)
        self.assertIn("earlier", body["error"])

    def test_status_counters_and_last_decision(self) -> None:
        self.post("/request", R1)
        self.post("/state", STATE_E1)
        self.post("/request", R1)  # duplicate
        self.post("/request", dict(R2, dst=2, src=2))  # invalid
        body = self.status()
        expected = {"configured": True, "method": "cost", "requests": 1, "duplicates": 1, "states": 1, "errors": 1,
                    "queue_mismatches": 0, "persons_mismatches": 0}
        self.assertEqual({key: body[key] for key in expected}, expected)
        decision = body["last_decision"]
        self.assertEqual((decision["request_id"], decision["elevator_id"]), ("R1", "E1"))
        e1 = decision["cars"][0]
        self.assertEqual((e1["cost_ms"], e1["arrival_ms"]), (19117, 22217))  # golden values of design 2.15


class StateTest(FakeEspCase):
    def setUp(self) -> None:
        self.start_fake()
        self.configure()
        self.post("/request", R1)

    def test_state_then_duplicate(self) -> None:
        self.assertEqual(self.post("/state", STATE_E1), (200, {"ok": True, "duplicate": False}))
        self.assertEqual(self.post("/state", STATE_E1), (200, {"ok": True, "duplicate": True}))

    def test_invalid_state_is_400(self) -> None:
        self.assertEqual(self.post("/state", dict(STATE_E1, elevator_id="E9"))[0], 400)
        # E2 does not stop at floor 5 (example configuration).
        self.assertEqual(self.post("/state", {"elevator_id": "E2", "time_s": 5.1, "floor": 0, "queue": [5]})[0], 400)
        self.assertEqual(self.post("/state", dict(STATE_E1, time_s=1.0))[0], 400)  # older than R1


class RoutingTest(FakeEspCase):
    def setUp(self) -> None:
        self.start_fake()

    def test_unknown_path_404(self) -> None:
        self.assertEqual(self.http("GET", "/reboot")[0], 404)
        self.assertEqual(self.http("POST", "/requests", "{}")[0], 404)

    def test_wrong_method_405(self) -> None:
        self.assertEqual(self.http("GET", "/request")[0], 405)
        self.assertEqual(self.http("POST", "/status", "{}")[0], 405)
        self.assertEqual(self.http("PUT", "/config", EXAMPLE_TEXT)[0], 405)

    def test_body_too_large_413(self) -> None:
        self.configure()
        status, body = self.http("POST", "/request", " " * 9000 + json.dumps(R1))
        self.assertEqual(status, 413, body)


class FailureOptionsTest(FakeEspCase):
    """The two options that imitate a failing board (design 5.7)."""

    def test_delay_ms_delays_every_reply(self) -> None:
        self.start_fake(delay_ms=300)
        started = time.perf_counter()
        status, _ = self.http("GET", "/status")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(time.perf_counter() - started, 0.3)

    def test_stop_after_closes_connections_without_reply(self) -> None:
        self.start_fake(stop_after=1)
        self.configure()
        self.assertEqual(self.post("/request", R1)[0], 200)
        with self.assertRaises((http.client.RemoteDisconnected, ConnectionError)):
            self.http("GET", "/status")
        with self.assertRaises((http.client.RemoteDisconnected, ConnectionError)):
            self.post("/request", R2)


class FakeEspCliTest(unittest.TestCase):
    def test_fake_esp_options(self) -> None:
        args = build_parser().parse_args(["fake-esp", "--port", "0", "--delay-ms", "1500", "--stop-after", "3"])
        self.assertEqual((args.port, args.delay_ms, args.stop_after), (0, 1500, 3))

    def test_negative_options_rejected(self) -> None:
        with mock.patch("sys.stderr"):
            self.assertEqual(main(["fake-esp", "--delay-ms", "-1"]), 2)


if __name__ == "__main__":
    unittest.main()
