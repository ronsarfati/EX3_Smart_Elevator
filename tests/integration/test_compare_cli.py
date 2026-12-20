"""T13 acceptance: ``compare --seeds 2`` runs the full 3 x 4 x 2 x 2 = 48-run grid and writes its 3 files."""

import contextlib
import csv
import io
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from elevator.cli import main
from tests import EXAMPLE_CONFIG, REPO_ROOT

TRAFFIC_DIR = REPO_ROOT / "configs" / "traffic"


def quiet_main(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class CompareCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.out = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def compare(self, *extra: str) -> tuple[int, str, str]:
        return quiet_main("compare", "--config", str(EXAMPLE_CONFIG), "--out", str(self.out), *extra)

    def test_two_seeds_run_48_runs_and_write_files(self) -> None:
        code, stdout, stderr = self.compare("--traffic-dir", str(TRAFFIC_DIR), "--seeds", "2")
        self.assertEqual(code, 0, stderr)
        self.assertIn("48 runs", stdout)
        with (self.out / "compare.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 48)
        self.assertEqual(Counter(r["method"] for r in rows), {"cost": 16, "round_robin": 16, "nearest": 16})
        self.assertEqual({r["seed"] for r in rows}, {"1", "2"})
        self.assertEqual(len({(r["profile"], r["load"]) for r in rows}), 8)
        # Every passenger of every run is delivered (passengers == generated requests).
        self.assertTrue(all(r["passengers"] == r["requests"] for r in rows))
        summary = json.loads((self.out / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(len(summary["cells"]), 8)
        for cell in summary["cells"]:
            for comparison in cell["comparisons"].values():
                self.assertEqual(comparison["n"], 2)
                self.assertLessEqual(comparison["ci_low_s"], comparison["ci_high_s"])
        self.assertTrue((self.out / "summary.md").read_text(encoding="utf-8").startswith("# Experiment summary"))

    def test_one_seed_is_invalid_input(self) -> None:
        code, _, stderr = self.compare("--traffic-dir", str(TRAFFIC_DIR), "--seeds", "1")
        self.assertEqual(code, 2)
        self.assertIn("at least 2 seeds", stderr)
        self.assertFalse((self.out / "compare.csv").exists())

    def test_missing_traffic_folder_is_invalid_input(self) -> None:
        code, _, stderr = self.compare("--traffic-dir", str(self.out / "nope"), "--seeds", "2")
        self.assertEqual(code, 2)
        self.assertIn("traffic folder not found", stderr)

    def test_badly_named_traffic_file_is_invalid_input(self) -> None:
        folder = self.out / "traffic"
        folder.mkdir()
        (folder / "lunch_light.json").write_text('{"profile": "interfloor"}', encoding="utf-8")
        code, _, stderr = self.compare("--traffic-dir", str(folder), "--seeds", "2")
        self.assertEqual(code, 2)
        self.assertIn("lunch_light.json", stderr)


if __name__ == "__main__":
    unittest.main()
