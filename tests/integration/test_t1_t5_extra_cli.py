"""Independent integration tests of T1 and T5 (tester): the ``generate`` command end to end.

Covers design 2.13 / D19 / D20 (same seed -> same file, also across separate processes with
different hash seeds), design 3 / 11 (exit codes: 0 ok, 2 invalid input, never a traceback).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXAMPLE_CONFIG = REPO / "configs" / "example.config.json"


def run_cli(*args: str, hash_seed: str = "0") -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONHASHSEED=hash_seed)
    return subprocess.run(
        [sys.executable, "-m", "elevator", *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


class GenerateEndToEndTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def traffic(self, **settings: object) -> str:
        path = self.dir / "traffic.json"
        path.write_text(json.dumps(settings), encoding="utf-8")
        return str(path)

    def test_same_seed_identical_across_two_processes_with_different_hash_seeds(self) -> None:
        """Covers D19/D20 (same seed -> same run), design 2.13 (string-seeded stream, platform independent)."""
        traffic = self.traffic(profile="lunch", duration_s=300, num_requests=400)
        outputs = []
        for hash_seed in ("1", "987654"):
            out = self.dir / f"r_{hash_seed}.csv"
            result = run_cli("generate", "--config", str(EXAMPLE_CONFIG), "--traffic", traffic, "--out", str(out), hash_seed=hash_seed)
            self.assertEqual(result.returncode, 0, result.stderr)
            outputs.append(out.read_bytes())
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0].count(b"\n"), 401)

    def test_seed_option_equals_config_seed(self) -> None:
        """Covers design 5.1 with_seed via ``--seed`` (D20: the seed replaces the file's seed)."""
        a, b = self.dir / "a.csv", self.dir / "b.csv"
        self.assertEqual(run_cli("generate", "--config", str(EXAMPLE_CONFIG), "--out", str(a)).returncode, 0)
        self.assertEqual(run_cli("generate", "--config", str(EXAMPLE_CONFIG), "--seed", "42", "--out", str(b)).returncode, 0)
        self.assertEqual(a.read_bytes(), b.read_bytes())  # the example's seed is 42
        c = self.dir / "c.csv"
        self.assertEqual(run_cli("generate", "--config", str(EXAMPLE_CONFIG), "--seed", "43", "--out", str(c)).returncode, 0)
        self.assertNotEqual(a.read_bytes(), c.read_bytes())

    def test_default_file_shape(self) -> None:
        """Covers design C8 defaults (50 requests), R57-R59 (header, 3 decimals, IDs in time order)."""
        out = self.dir / "r.csv"
        self.assertEqual(run_cli("generate", "--config", str(EXAMPLE_CONFIG), "--out", str(out)).returncode, 0)
        lines = out.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "request_id,time_s,src,dst")
        self.assertEqual(len(lines), 51)
        for i, line in enumerate(lines[1:], 1):
            request_id, time_s, _, _ = line.split(",")
            self.assertEqual(request_id, f"R{i}")
            self.assertRegex(time_s, r"^\d+\.\d{3}$")

    def test_invalid_traffic_exits_2_with_every_issue(self) -> None:
        """Covers design 11 (exit 2, every issue on stderr), D25."""
        traffic = self.traffic(profile="rush", num_requests=0)
        result = run_cli("generate", "--config", str(EXAMPLE_CONFIG), "--traffic", traffic, "--out", str(self.dir / "x.csv"))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len([l for l in result.stderr.splitlines() if l.strip()]), 2)
        self.assertFalse((self.dir / "x.csv").exists())

    def test_non_utf8_traffic_file_exits_2_without_traceback(self) -> None:
        """Covers design 11 (invalid input -> exit 2). Currently a UnicodeDecodeError traceback, exit 1 (BUG)."""
        path = self.dir / "t.json"
        path.write_bytes(b'{"profile": "\xe9"}')
        result = run_cli("generate", "--config", str(EXAMPLE_CONFIG), "--traffic", str(path), "--out", str(self.dir / "x.csv"))
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, 2)

    def test_huge_integer_seed_in_config_exits_cleanly(self) -> None:
        """Covers design 11 (no traceback on any input file). Currently OverflowError traceback, exit 1 (BUG)."""
        text = EXAMPLE_CONFIG.read_text(encoding="utf-8").replace('"seed": 42', '"seed": ' + "9" * 400)
        path = self.dir / "c.json"
        path.write_text(text, encoding="utf-8")
        result = run_cli("generate", "--config", str(path), "--out", str(self.dir / "x.csv"))
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn(result.returncode, (0, 2))


if __name__ == "__main__":
    unittest.main()
