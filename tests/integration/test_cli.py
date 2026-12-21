"""T1 acceptance tests: the CLI skeleton, its five subcommands and the copied contract example."""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from elevator.cli import main
from tests import CONTRACT_DIR, EXAMPLE_CONFIG, REPO_ROOT

COMMANDS = ("generate", "run", "compare", "serve", "fake-esp")


def quiet_main(*args: str) -> int:
    """Call ``main`` in-process, hiding its messages from the test output."""
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return main(list(args))


def run_cli(*args: str) -> subprocess.CompletedProcess:
    """Run ``python -m elevator`` in a real subprocess from the repository root."""
    return subprocess.run(
        [sys.executable, "-m", "elevator", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )


class CliSkeletonTest(unittest.TestCase):
    def test_help_lists_every_command(self) -> None:
        result = run_cli("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        for command in COMMANDS:
            self.assertIn(command, result.stdout)

    def test_each_command_has_help(self) -> None:
        for command in COMMANDS:
            with self.subTest(command=command):
                result = run_cli(command, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage", result.stdout)

    def test_missing_command_is_a_usage_error(self) -> None:
        self.assertEqual(quiet_main(), 2)

    def test_invalid_esp_options_exit_2(self) -> None:
        # Valid options start servers (tested in tests/link/ and test_gui_api.py); invalid ones must be
        # refused before anything listens.
        self.assertEqual(quiet_main("fake-esp", "--delay-ms", "-5"), 2)
        self.assertEqual(quiet_main("fake-esp", "--stop-after", "x"), 2)
        self.assertEqual(quiet_main("serve", "--config", str(EXAMPLE_CONFIG), "--esp", "https://192.168.4.1"), 2)

    def test_example_config_is_a_byte_copy_of_the_contract(self) -> None:
        expected = (CONTRACT_DIR / "example.config.json").read_bytes()
        self.assertEqual(EXAMPLE_CONFIG.read_bytes(), expected)


class GenerateCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_generate_with_defaults(self) -> None:
        out = self.dir / "x.csv"
        result = run_cli("generate", "--config", "configs/example.config.json", "--out", str(out))
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = out.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "request_id,time_s,src,dst")
        self.assertEqual(len(lines), 1 + 50)  # default of design C8

    def test_generate_with_traffic_and_seed(self) -> None:
        traffic = self.dir / "t.json"
        traffic.write_text('{"profile": "interfloor", "num_requests": 7}', encoding="utf-8")
        out_a, out_b = self.dir / "a.csv", self.dir / "b.csv"
        for out, seed in ((out_a, "1"), (out_b, "2")):
            code = quiet_main("generate", "--config", str(EXAMPLE_CONFIG), "--traffic", str(traffic), "--seed", seed, "--out", str(out))
            self.assertEqual(code, 0)
        self.assertEqual(len(out_a.read_text(encoding="utf-8").splitlines()), 8)
        self.assertNotEqual(out_a.read_bytes(), out_b.read_bytes())

    def test_generate_creates_missing_parent_folders(self) -> None:
        out = self.dir / "some" / "missing" / "dir" / "x.csv"
        code = quiet_main("generate", "--config", str(EXAMPLE_CONFIG), "--out", str(out))
        self.assertEqual(code, 0)
        self.assertEqual(out.read_text(encoding="utf-8").splitlines()[0], "request_id,time_s,src,dst")

    def test_invalid_input_exits_2_with_every_issue(self) -> None:
        traffic = self.dir / "t.json"
        traffic.write_text('{"profile": "rush", "num_requests": 0}', encoding="utf-8")
        result = run_cli("generate", "--config", str(EXAMPLE_CONFIG), "--traffic", str(traffic), "--out", str(self.dir / "x.csv"))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(result.stderr.strip().splitlines()), 2, result.stderr)

    def test_missing_config_exits_2(self) -> None:
        code = quiet_main("generate", "--config", str(self.dir / "none.json"), "--out", str(self.dir / "x.csv"))
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
