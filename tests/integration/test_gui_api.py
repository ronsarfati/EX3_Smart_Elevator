"""T14 acceptance: the GUI back end (``LiveSession`` + ``GuiServer``) over real HTTP (design 5.8, 7.3).

Every test starts its own server on an ephemeral port (port 0) bound to 127.0.0.1.
"""

import contextlib
import io
import json
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from elevator.files.config_validator import load_config
from elevator.gui.scenarios import ScenarioCatalog
from elevator.gui.server import GuiServer
from elevator.gui.session import LiveSession
from tests import EXAMPLE_CONFIG, REPO_ROOT

WEB_DIR = REPO_ROOT / "web"
TRAFFIC_DIR = REPO_ROOT / "configs" / "traffic"

TOP_KEYS = {
    "time_s", "playing", "speed", "method", "mode", "fallback_reason", "waiting_for_esp", "esp",
    "building", "cars", "waiting", "last_decision", "metrics", "queue_mismatches", "log",
}
CAR_KEYS = {"id", "floors", "position", "floor", "direction", "speed", "phase", "doors", "persons", "load_kg", "capacity", "queue", "riders"}
WAITING_KEYS = {"id", "src", "dst", "elevator_id", "since_s", "refused"}
DECISION_KEYS = {"request_id", "elevator_id", "source", "overflow", "cars"}
DECISION_CAR_KEYS = {"elevator_id", "eligible", "capacity_ok", "cost_s"}
METRIC_KEYS = {"delivered", "mean_total_s", "mean_wait_s", "retries"}


class GuiApiTest(unittest.TestCase):
    def setUp(self) -> None:
        # The server logs every refused request on stderr (useful in a terminal, noise in tests).
        self.server_log = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.results_path = Path(self._tmp.name) / "summary.json"  # absent unless a test writes it
        config = load_config(EXAMPLE_CONFIG)
        catalog = ScenarioCatalog(config, None, TRAFFIC_DIR)
        self.session = LiveSession.from_catalog(catalog, "cost", "empty", self.results_path)
        self.server = GuiServer(self.session, WEB_DIR, 0)
        self.session.start()
        self.server.start_in_thread()
        self.addCleanup(self.session.stop)
        self.addCleanup(self.server.shutdown)
        host, port = self.server.address
        self.base = f"http://{host}:{port}"

    # ----- helpers -----

    def get(self, path: str) -> tuple[int, dict]:
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def post(self, path: str, body: object) -> tuple[int, dict]:
        request = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def wait_for(self, predicate, timeout_s: float = 2.0) -> dict:
        """Poll /api/state until ``predicate(state)`` holds; fail after ``timeout_s``."""
        deadline = time.monotonic() + timeout_s
        while True:
            _, state = self.get("/api/state")
            if predicate(state):
                return state
            if time.monotonic() > deadline:
                self.fail(f"condition not met within {timeout_s} s; last state time {state['time_s']}")
            time.sleep(0.02)

    # ----- tests -----

    def test_server_is_bound_to_localhost_only(self) -> None:
        self.assertEqual(self.server.address[0], "127.0.0.1")
        self.assertNotEqual(self.server.address[1], 0)

    def test_state_has_every_key_of_design_7_3(self) -> None:
        status, state = self.get("/api/state")
        self.assertEqual(status, 200)
        self.assertLessEqual(TOP_KEYS, set(state))
        self.assertEqual(state["mode"], "pc")
        self.assertEqual(state["method"], "cost")
        self.assertEqual(set(state["building"]), {"name", "floors", "lobby"})
        self.assertEqual(state["building"]["lobby"], 0)
        self.assertEqual(len(state["cars"]), 2)
        for car in state["cars"]:
            self.assertLessEqual(CAR_KEYS, set(car))
            self.assertIn(car["doors"], ("closed", "opening", "open", "closing"))
        self.assertEqual(state["cars"][1]["floors"], [0, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20])
        self.assertLessEqual(METRIC_KEYS, set(state["metrics"]))
        self.assertIsNone(state["last_decision"])

    def test_valid_request_is_accepted_then_waiting_within_2_s_at_speed_20(self) -> None:
        self.assertEqual(self.post("/api/control", {"action": "speed", "speed": 20}), (200, {"ok": True}))
        # Floor 7 -> -2: only E1 serves -2 and it starts at 0, so the passenger waits several seconds.
        status, body = self.post("/api/request", {"src": 7, "dst": -2})
        self.assertEqual((status, body), (200, {"request_id": "W1"}))
        state = self.wait_for(lambda s: any(w["id"] == "W1" for w in s["waiting"]))
        waiting = next(w for w in state["waiting"] if w["id"] == "W1")
        self.assertLessEqual(WAITING_KEYS, set(waiting))
        self.assertEqual((waiting["src"], waiting["dst"], waiting["elevator_id"]), (7, -2, "E1"))
        decision = state["last_decision"]
        self.assertLessEqual(DECISION_KEYS, set(decision))
        self.assertEqual(decision["request_id"], "W1")
        for car in decision["cars"]:
            self.assertLessEqual(DECISION_CAR_KEYS, set(car))
        # A second entry gets the next ID.
        self.assertEqual(self.post("/api/request", {"src": 0, "dst": 12}), (200, {"request_id": "W2"}))

    def test_invalid_requests_are_400_and_the_run_continues(self) -> None:
        status, body = self.post("/api/request", {"src": 3, "dst": 3})
        self.assertEqual(status, 400)
        self.assertIn("src and dst", body["error"])
        # Not a building floor, wrong type (true is not an integer), missing key, not an object.
        for bad in ({"src": 0, "dst": 99}, {"src": True, "dst": 3}, {"src": 0}, [0, 1]):
            with self.subTest(body=bad):
                self.assertEqual(self.post("/api/request", bad)[0], 400)
        # The run continues and rejected entries do not consume IDs: the first valid one is W1.
        self.assertEqual(self.post("/api/request", {"src": 0, "dst": 5}), (200, {"request_id": "W1"}))

    def test_speed_and_play_pause(self) -> None:
        self.assertEqual(self.post("/api/control", {"action": "speed", "speed": 5})[0], 200)
        self.assertEqual(self.wait_for(lambda s: s["speed"] == 5)["speed"], 5)
        self.assertEqual(self.post("/api/control", {"action": "speed", "speed": 3})[0], 400)
        self.assertEqual(self.post("/api/control", {"action": "jump"})[0], 400)
        self.assertEqual(self.post("/api/control", {"action": "pause"})[0], 200)
        paused = self.wait_for(lambda s: not s["playing"])
        time.sleep(0.2)
        self.assertEqual(self.get("/api/state")[1]["time_s"], paused["time_s"])
        self.assertEqual(self.post("/api/control", {"action": "play"})[0], 200)
        self.wait_for(lambda s: s["playing"] and s["time_s"] > paused["time_s"])

    def test_hold_door(self) -> None:
        status, body = self.post("/api/hold_door", {"elevator_id": "E1"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertIn("E1", body["message"])  # doors closed at start: "nothing done" message
        self.assertEqual(self.post("/api/hold_door", {"elevator_id": "E9"})[0], 400)
        # Doors open: a passenger at E1's floor (0) makes the car open its doors.
        self.post("/api/control", {"action": "pause"})
        self.post("/api/request", {"src": 0, "dst": -2})
        self.wait_for(lambda s: s["last_decision"] is not None)
        self.post("/api/control", {"action": "play"})
        self.wait_for(lambda s: s["cars"][0]["doors"] == "open", timeout_s=5.0)
        status, body = self.post("/api/hold_door", {"elevator_id": "E1"})
        self.assertEqual(status, 200)
        self.assertIn("5 s", body["message"])

    def test_results_404_without_file_then_200(self) -> None:
        self.assertEqual(self.get("/api/results"), (404, {"error": "run compare first"}))
        self.results_path.write_text(json.dumps({"cells": []}), encoding="utf-8")
        self.assertEqual(self.get("/api/results"), (200, {"cells": []}))

    def test_reset_changes_method_and_scenario(self) -> None:
        status, options = self.get("/api/options")
        self.assertEqual(status, 200)
        self.assertIn("up_peak_light", [s["name"] for s in options["scenarios"]])
        self.assertEqual(self.post("/api/reset", {"method": "nearest", "scenario": "up_peak_light"}), (200, {"ok": True}))
        state = self.wait_for(lambda s: s["method"] == "nearest")
        self.assertEqual(state["scenario"], "up_peak_light")
        self.assertEqual(self.post("/api/reset", {"method": "magic", "scenario": "empty"})[0], 400)
        self.assertEqual(self.post("/api/reset", {"method": "cost", "scenario": "nope"})[0], 400)

    def test_unknown_routes_and_bad_json(self) -> None:
        self.assertEqual(self.get("/api/nothing")[0], 404)
        self.assertEqual(self.get("/../elevator/cli.py")[0], 404)
        request = urllib.request.Request(self.base + "/api/request", data=b"{not json", headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=5)
        with caught.exception as error:
            self.assertEqual(error.code, 400)
            self.assertIn("not valid JSON", json.loads(error.read())["error"])


if __name__ == "__main__":
    unittest.main()
