"""Firmware checks (T20, D28, D33).

The compile tests are SLOW (about 30 s with a warm cache, several minutes on the first build) and need
``arduino-cli`` with the ``esp32:esp32`` core, so they only run when ``FIRMWARE_BUILD=1``:

    FIRMWARE_BUILD=1 python3 -m unittest tests.link.test_firmware_build -v

Otherwise they are skipped with a visible reason. The sketch is compiled from a temporary copy in which
``secrets.example.h`` plays the role of ``secrets.h``, so no credentials file is ever created in the repository.
The secrets test (git only) always runs.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import REPO_ROOT

SKETCH_DIR = REPO_ROOT / "firmware" / "elevator_esp32"
SKETCH_NAME = SKETCH_DIR.name  # arduino-cli requires the folder name to match the .ino name
# Same FQBN and flags as firmware/README.md (USB CDC on boot: Serial over the native USB-C port).
FQBN = "esp32:esp32:esp32c6:CDCOnBoot=cdc"
LIBRARIES = [REPO_ROOT / "cpp" / "ElevatorCore", REPO_ROOT / "cpp" / "third_party"]
COMPILE_TIMEOUT_S = 900
SIZE_LINE = re.compile(r"Sketch uses (\d+) bytes .* Maximum is (\d+) bytes")


def _firmware_skip_reason() -> str | None:
    """Why the compile tests cannot run here, or None when they can."""
    if os.environ.get("FIRMWARE_BUILD") != "1":
        return "slow firmware compile skipped: set FIRMWARE_BUILD=1 to run it"
    if shutil.which("arduino-cli") is None:
        return "arduino-cli not found: firmware compile skipped (see firmware/README.md)"
    cores = subprocess.run(["arduino-cli", "core", "list"], capture_output=True, text=True, check=False)
    if "esp32:esp32" not in cores.stdout:
        return "esp32:esp32 core not installed: run `arduino-cli core install esp32:esp32`"
    return None


def _compile(sketch: Path) -> subprocess.CompletedProcess[str]:
    """Runs the documented arduino-cli command on ``sketch``; English output so the size line can be parsed."""
    command = ["arduino-cli", "compile", "--fqbn", FQBN, "--warnings", "all",
               "--build-property", "compiler.cpp.extra_flags=-ffp-contract=off"]
    for library in LIBRARIES:
        command += ["--library", str(library)]
    command.append(str(sketch))
    env = dict(os.environ, LANG="C", LC_ALL="C")
    return subprocess.run(command, capture_output=True, text=True, env=env, timeout=COMPILE_TIMEOUT_S, check=False)


class FirmwareCompileTest(unittest.TestCase):
    """Compiles the real sketch for the ESP32-C6 (no board needed, nothing is uploaded)."""

    def setUp(self) -> None:
        reason = _firmware_skip_reason()
        if reason is not None:
            self.skipTest(reason)
        workdir = tempfile.TemporaryDirectory()
        self.addCleanup(workdir.cleanup)
        self.sketch = Path(workdir.name) / SKETCH_NAME
        self.sketch.mkdir()
        shutil.copy(SKETCH_DIR / f"{SKETCH_NAME}.ino", self.sketch)

    def test_compiles_with_example_secrets_and_fits_in_flash(self) -> None:
        shutil.copy(SKETCH_DIR / "secrets.example.h", self.sketch / "secrets.h")
        result = _compile(self.sketch)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertNotIn("warning:", output)
        sizes = SIZE_LINE.search(output)
        self.assertIsNotNone(sizes, output)
        used, maximum = int(sizes.group(1)), int(sizes.group(2))
        self.assertLessEqual(used, maximum)

    def test_missing_secrets_fails_with_clear_message(self) -> None:
        result = _compile(self.sketch)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("secrets.h is missing", result.stdout + result.stderr)


class FirmwareSecretsTest(unittest.TestCase):
    """D33: the real credentials file is ignored by git, the template is tracked."""

    def setUp(self) -> None:
        if shutil.which("git") is None or not (REPO_ROOT / ".git").exists():
            self.skipTest("git or the .git folder not available")

    def _ignored(self, relative: str) -> bool:
        result = subprocess.run(["git", "check-ignore", "-q", relative], cwd=REPO_ROOT, check=False)
        return result.returncode == 0

    def test_secrets_h_is_ignored(self) -> None:
        self.assertTrue(self._ignored("firmware/elevator_esp32/secrets.h"))

    def test_secrets_example_is_not_ignored(self) -> None:
        self.assertFalse(self._ignored("firmware/elevator_esp32/secrets.example.h"))


if __name__ == "__main__":
    unittest.main()
