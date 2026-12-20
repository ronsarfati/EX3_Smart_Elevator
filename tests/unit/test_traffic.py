"""T4 acceptance tests: ``traffic.json`` settings (D19, design C8)."""

import tempfile
import unittest
from pathlib import Path

from elevator.errors import InvalidInputError
from elevator.files.traffic import TrafficSettings, load_traffic


class LoadTrafficTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def load(self, text: str) -> TrafficSettings:
        path = Path(self._tmp.name) / "traffic.json"
        path.write_text(text, encoding="utf-8")
        return load_traffic(path)

    def assert_rejected(self, text: str, path: str) -> None:
        with self.assertRaises(InvalidInputError) as ctx:
            self.load(text)
        self.assertIn(path, [issue.path for issue in ctx.exception.issues])

    def test_defaults_without_file(self) -> None:
        settings = load_traffic(None)
        self.assertEqual((settings.profile, settings.duration_s, settings.num_requests), ("up_peak", 600.0, 50))
        self.assertEqual(settings.shares(), (0.90, 0.0, 0.10))

    def test_every_key_is_optional(self) -> None:
        self.assertEqual(self.load("{}"), TrafficSettings())
        self.assertEqual(self.load('{"profile": "lunch"}'), TrafficSettings(profile="lunch"))

    def test_full_file(self) -> None:
        settings = self.load('{"profile": "interfloor", "duration_s": 300, "num_requests": 150}')
        self.assertEqual(settings, TrafficSettings("interfloor", 300.0, 150))
        self.assertEqual(settings.shares(), (0.0, 0.0, 1.0))

    def test_profile_shares(self) -> None:
        self.assertEqual(TrafficSettings("down_peak").shares(), (0.0, 0.90, 0.10))
        self.assertEqual(TrafficSettings("lunch").shares(), (0.45, 0.45, 0.10))

    def test_bad_keys_and_values(self) -> None:
        self.assert_rejected('{"profile": "up_peak", "seed": 3}', "seed")
        self.assert_rejected('{"profile": "rush"}', "profile")
        self.assert_rejected('{"duration_s": 0}', "duration_s")
        self.assert_rejected('{"duration_s": true}', "duration_s")
        self.assert_rejected('{"num_requests": 0}', "num_requests")
        self.assert_rejected('{"num_requests": 100001}', "num_requests")
        self.assert_rejected('{"num_requests": 2.5}', "num_requests")
        self.assert_rejected("[]", "(root)")

    def test_errors_name_the_file(self) -> None:
        with self.assertRaises(InvalidInputError) as ctx:
            self.load('{"profile": "rush", "num_requests": -1}')
        self.assertEqual(len(ctx.exception.issues), 2)
        self.assertTrue(ctx.exception.source.endswith("traffic.json"))


if __name__ == "__main__":
    unittest.main()
