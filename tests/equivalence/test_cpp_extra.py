"""Independent tests of the C++ port (T16-T17): builder, process wrapper, alloc_cli protocol, comparison
helper and strict JSON codec. Written by the tester, separately from the coder's tests.

Covers D1, D16, D25, D29, D30, R71, design 5.7, 7.1 and C9. Every test states what it covers.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from math import nextafter
from pathlib import Path
from typing import Any
from unittest import mock

from elevator.domain.messages import Request
from elevator.errors import CppCoreError, ElevatorError
from elevator.files.config_validator import ConfigValidator
from elevator.files.message_validator import MessageValidator
from elevator.files.strict_json import loads_strict
from elevator.remote import cpp_process
from elevator.remote.cpp_process import CppBuilder, CppCoreProcess
from elevator.remote.replay import CppCoreDriver, PythonCoreDriver, ReplayReport, SequenceReplayer, first_difference
from elevator.core.allocators import make_allocator
from elevator.timeutil import to_ms
from tests import REPO_ROOT
from tests.equivalence import cpp_support
from tests.equivalence.cpp_support import CppTestCase, alloc_cli_binary, example_raw

REQ_E1 = {"request_id": "a", "time_s": 0, "src": 0, "dst": 3}  # only E1 serves floor 3 in the example


def compiler_or_skip() -> str:
    compiler = CppBuilder(REPO_ROOT).find_compiler()
    if compiler is None:
        raise unittest.SkipTest(cpp_support.NO_COMPILER_REASON)
    return compiler


def write_script(directory: Path, name: str, body: str) -> Path:
    """An executable /bin/sh script used as a fake alloc_cli."""
    path = directory / name
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# ===================================================================================== CppBuilder


class CppBuilderExtraTest(unittest.TestCase):
    """Covers design 5.7 CppBuilder, D29 (no compiler -> skip, build failure -> error)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        shutil.copytree(REPO_ROOT / "cpp", self.root / "cpp")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rebuilds_only_when_a_source_is_newer(self) -> None:
        """Covers 5.7 'compile when missing or older than any C++ source' (header and third-party included)."""
        compiler_or_skip()
        builder = CppBuilder(self.root)
        binary = builder.ensure_built()
        self.assertTrue(binary.exists())
        first = binary.stat().st_mtime_ns
        # Up to date: a second call must not rebuild (same file, same time).
        with mock.patch.object(cpp_process.subprocess, "run", side_effect=AssertionError("rebuilt")):
            self.assertEqual(builder.ensure_built(), binary)
        self.assertEqual(binary.stat().st_mtime_ns, first)
        for source in (self.root / "cpp" / "ElevatorCore" / "src" / "motion.h",
                       self.root / "cpp" / "third_party" / "ArduinoJson.h",
                       self.root / "cpp" / "tools" / "alloc_cli.cpp"):
            with self.subTest(source=source.name):
                future = binary.stat().st_mtime + 60
                os.utime(source, (future, future))
                before = binary.stat().st_mtime_ns
                builder.ensure_built()
                # A fresh binary replaced the old one (os.replace of a new file).
                self.assertNotEqual(binary.stat().st_mtime_ns, before)
                os.utime(binary, (future + 1, future + 1))  # keep the binary newer than every source

    def test_compile_failure_is_an_error_not_a_skip_and_leaves_no_temporary_file(self) -> None:
        """Covers D29: a broken source raises CppCoreError with the compiler message; the stale binary is never used."""
        compiler_or_skip()
        builder = CppBuilder(self.root)
        binary = builder.ensure_built()
        broken = self.root / "cpp" / "ElevatorCore" / "src" / "timeline.cpp"
        broken.write_text(broken.read_text(encoding="utf-8") + "\n#error deliberate tester failure\n", encoding="utf-8")
        future = binary.stat().st_mtime + 60
        os.utime(broken, (future, future))
        with self.assertRaises(CppCoreError) as caught:
            builder.ensure_built()
        self.assertIn("deliberate tester failure", str(caught.exception))
        self.assertIn("C++ build failed", str(caught.exception))
        self.assertFalse((binary.parent / "alloc_cli.tmp").exists())
        # Still broken: the old binary must not be considered up to date.
        with self.assertRaises(CppCoreError):
            builder.ensure_built()

    def test_alloc_cli_binary_propagates_a_build_failure_instead_of_skipping(self) -> None:
        """Covers D29 in the test helper: a build failure fails the suite, it is not hidden as a skip."""
        compiler_or_skip()
        (self.root / "cpp" / "tools" / "alloc_cli.cpp").write_text("this is not C++\n", encoding="utf-8")
        with mock.patch.object(cpp_support, "REPO_ROOT", self.root), mock.patch.object(cpp_support, "_binary", None):
            with self.assertRaises(CppCoreError):
                cpp_support.alloc_cli_binary()

    def test_bad_cxx_gives_no_compiler_and_a_visible_skip(self) -> None:
        """Covers D29 / 5.7: $CXX naming a missing or broken compiler -> find_compiler None, helper skips with the reason."""
        broken = write_script(self.root, "fake_cxx", "echo 'install the developer tools' >&2\nexit 1")
        for value in ("/nonexistent/dir/c++", str(broken)):
            with self.subTest(cxx=value), mock.patch.dict(os.environ, {"CXX": value}):
                builder = CppBuilder(self.root)
                self.assertIsNone(builder.find_compiler())
                with self.assertRaises(CppCoreError) as caught:
                    builder.ensure_built()  # no binary in the copy yet
                self.assertIn("no C++ compiler found", str(caught.exception))
                with mock.patch.object(cpp_support, "REPO_ROOT", self.root), \
                        mock.patch.object(cpp_support, "_binary", None):
                    with self.assertRaises(unittest.SkipTest) as skipped:
                        cpp_support.alloc_cli_binary()
                    self.assertEqual(str(skipped.exception), cpp_support.NO_COMPILER_REASON)

    def test_explicit_compiler_argument_wins_over_cxx(self) -> None:
        """Covers 5.7: CppBuilder(compiler=...) is used before $CXX."""
        compiler = compiler_or_skip()
        with mock.patch.dict(os.environ, {"CXX": "/nonexistent/c++"}):
            self.assertEqual(CppBuilder(self.root, compiler=compiler).find_compiler(), shutil.which(compiler))


# ===================================================================================== CppCoreProcess


class CppCoreProcessExtraTest(unittest.TestCase):
    """Covers design 5.7 CppCoreProcess: errors are CppCoreError with the stderr tail; close idempotent; quit -> 0."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_process_that_dies_gives_cpp_core_error_with_stderr_and_exit_code(self) -> None:
        """Covers 5.7: a dead process -> CppCoreError naming the exit code and the end of stderr."""
        script = write_script(self.dir, "die", "echo 'fatal: tester boom' >&2\nexit 3")
        process = CppCoreProcess(script)
        process.start()
        try:
            with self.assertRaises(CppCoreError) as caught:
                process.call({"cmd": "snapshot"})
            self.assertIn("tester boom", str(caught.exception))
            self.assertIn("exit code 3", str(caught.exception))
        finally:
            process.close()

    def test_stderr_tail_is_bounded_and_keeps_the_end(self) -> None:
        """Covers 5.7 'stderr tail': only the last part of a long stderr is kept, including its end."""
        script = write_script(self.dir, "noisy", "head -c 6000 /dev/zero | tr '\\0' 'x' >&2\necho THE_END >&2\nexit 1")
        with CppCoreProcess(script) as process:
            with self.assertRaises(CppCoreError) as caught:
                process.call({"cmd": "snapshot"})
        message = str(caught.exception)
        self.assertIn("THE_END", message)
        self.assertLess(len(message), 2300)

    def test_killed_real_alloc_cli_gives_cpp_core_error(self) -> None:
        """Covers 5.7: alloc_cli killed between calls -> CppCoreError, not a hang or a raw OSError."""
        process = CppCoreProcess(alloc_cli_binary())
        process.start()
        try:
            self.assertIs(process.call({"cmd": "snapshot"})["ok"], False)  # not configured, but alive
            process._process.kill()  # type: ignore[union-attr]
            process._process.wait()  # type: ignore[union-attr]
            with self.assertRaises(CppCoreError) as caught:
                process.call({"cmd": "snapshot"})
            self.assertIn("exit code", str(caught.exception))
        finally:
            process.close()

    def test_non_json_and_non_object_replies_are_cpp_core_errors(self) -> None:
        """Covers 5.7: a reply that is not a JSON object -> CppCoreError."""
        for name, reply in (("garbage", "not json"), ("array", "[1,2]")):
            with self.subTest(reply=name):
                script = write_script(self.dir, name, f"read line\necho '{reply}'\nread line")
                with CppCoreProcess(script) as process:
                    with self.assertRaises(CppCoreError):
                        process.call({"cmd": "snapshot"})

    def test_invalid_utf8_reply_is_a_cpp_core_error(self) -> None:
        """Covers 5.7 'errors are CppCoreError': undecodable bytes from the process must not leak UnicodeDecodeError."""
        script = write_script(self.dir, "badutf8", "read line\nprintf '{\"ok\":true,\"x\":\"\\355\\240\\200\"}\\n'\nread line")
        with CppCoreProcess(script) as process:
            try:
                process.call({"cmd": "snapshot"})
            except CppCoreError:
                pass
            except UnicodeDecodeError as exc:  # pragma: no cover - this is the failure being reported
                self.fail(f"UnicodeDecodeError escaped CppCoreProcess.call: {exc}")

    def test_close_is_idempotent_and_quit_exits_with_code_0(self) -> None:
        """Covers 5.7 close() and 7.1 'quit: process exits with code 0'."""
        process = CppCoreProcess(alloc_cli_binary())
        process.close()  # before start: no effect
        process.start()
        popen = process._process
        self.assertIsNotNone(popen)
        process.close()
        process.close()
        self.assertEqual(popen.returncode, 0)  # type: ignore[union-attr]
        with self.assertRaises(CppCoreError):
            process.call({"cmd": "snapshot"})

    def test_quit_writes_nothing_and_exits_0_on_a_raw_pipe(self) -> None:
        """Covers 7.1: 'quit' gives no reply line and exit code 0; later lines are ignored."""
        import subprocess

        result = subprocess.run([str(alloc_cli_binary())], input='{"cmd":"quit"}\n{"cmd":"snapshot"}\n',
                                capture_output=True, text=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_close_kills_a_process_that_ignores_quit(self) -> None:
        """Covers 5.7 close(): a stuck process is killed after the timeout."""
        script = write_script(self.dir, "stuck", "trap '' TERM\nexec sleep 30")
        process = CppCoreProcess(script)
        process.start()
        popen = process._process
        started = time.monotonic()
        with mock.patch.object(cpp_process, "CLOSE_TIMEOUT_S", 0.3):
            process.close()
        self.assertLess(time.monotonic() - started, 10)
        self.assertIsNotNone(popen.returncode)  # type: ignore[union-attr]

    def test_start_errors_and_repeated_start(self) -> None:
        """Covers 5.7: missing binary -> CppCoreError; start() twice keeps the same process; newline refused."""
        with self.assertRaises(CppCoreError):
            CppCoreProcess(self.dir / "missing").start()
        with CppCoreProcess(alloc_cli_binary()) as process:
            pid = process._process.pid  # type: ignore[union-attr]
            process.start()
            self.assertEqual(process._process.pid, pid)  # type: ignore[union-attr]
            with self.assertRaises(ValueError):
                process.call_line('{"cmd":\n"snapshot"}')

    def test_concurrent_calls_never_mix_replies(self) -> None:
        """Covers 5.7 'one call at a time (lock)': 8 threads x 50 calls, each gets the reply of its own command."""
        with CppCoreProcess(alloc_cli_binary()) as process:
            self.assertIs(process.call({"cmd": "config", "method": "cost", "config": example_raw()})["ok"], True)
            failures: list[str] = []

            def worker(index: int) -> None:
                for i in range(50):
                    if (index + i) % 2:
                        reply = process.call({"cmd": "tables"})
                        ok = reply.get("ok") is True and "travel_ms" in reply["cars"][0]
                    else:
                        reply = process.call({"cmd": "snapshot"})
                        ok = reply.get("ok") is True and "phase" in reply["cars"][0]
                    if not ok:
                        failures.append(repr(reply)[:200])

            threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
            self.assertEqual(failures, [])


# ===================================================================================== alloc_cli protocol


class AllocCliProtocolTest(CppTestCase):
    """Covers design 7.1 commands and errors, C9 time rule, R71 commit rule."""

    def configure(self, raw: dict | None = None, method: str = "cost") -> None:
        self.cpp({"cmd": "config", "method": method, "config": raw or example_raw()})

    def snapshot(self) -> list[dict]:
        return self.cpp({"cmd": "snapshot"})["cars"]

    def refused(self, command: dict | str) -> dict:
        reply = self.process.call_line(command) if isinstance(command, str) else self.process.call(command)
        self.assertIs(reply.get("ok"), False, reply)
        self.assertTrue(reply.get("error") or reply.get("errors"), reply)
        return reply

    def valid_commands(self) -> dict[str, dict]:
        return {
            "config": {"cmd": "config", "method": "cost", "config": example_raw()},
            "state": {"cmd": "state", "state": {"elevator_id": "E1", "time_s": 1, "floor": 0, "queue": []}},
            "choose": {"cmd": "choose", "request": dict(REQ_E1)},
            "commit": {"cmd": "commit", "request": dict(REQ_E1), "elevator_id": "E1"},
            "snapshot": {"cmd": "snapshot"},
            "tables": {"cmd": "tables"},
            "plan": {"cmd": "plan", "anchor": {"floor": 0, "direction": 1, "stopped": True}, "riders": [], "waiting": []},
        }

    def test_unknown_and_missing_keys_are_refused_for_every_command(self) -> None:
        """Covers 7.1 'exact command objects': extra key and each missing key -> ok:false, process keeps working."""
        for name, command in self.valid_commands().items():
            with self.subTest(cmd=name, case="unknown key"):
                self.configure()
                self.assertIn("unknown key", self.refused(dict(command, typo=1))["error"])
            for key in command:
                if key == "cmd":
                    continue
                with self.subTest(cmd=name, case=f"missing {key}"):
                    self.configure()
                    reduced = {k: v for k, v in command.items() if k != key}
                    self.assertIn(f"missing key '{key}'", self.refused(reduced)["error"])
        self.configure()
        self.assertEqual(len(self.snapshot()), 2)

    def test_commands_before_config_are_refused_except_plan(self) -> None:
        """Covers 7.1 / C9: state, choose, commit, snapshot, tables need a configuration; plan does not."""
        with CppCoreProcess(alloc_cli_binary()) as fresh:
            for name, command in self.valid_commands().items():
                if name in ("config", "plan"):
                    continue
                with self.subTest(cmd=name):
                    reply = fresh.call(command)
                    self.assertIs(reply["ok"], False)
                    self.assertIn("not configured", reply.get("error", ""))
            self.assertIs(fresh.call(self.valid_commands()["plan"])["ok"], True)

    def test_non_command_lines_are_refused_and_the_loop_continues(self) -> None:
        """Covers 7.1 'errors never stop the loop'."""
        self.configure()
        for line in ("", "   ", "[]", "42", '"cmd"', '{"cmd":1}', '{"cmd":null}', '{"cmd":"bogus"}', '{"cmd":"QUIT"}',
                     "\ufeff{\"cmd\":\"snapshot\"}", '{"cmd":"snapshot"} {"cmd":"snapshot"}'):
            with self.subTest(line=line):
                self.refused(line)
        self.assertEqual(len(self.snapshot()), 2)

    def test_duplicate_state_is_reported_per_car(self) -> None:
        """Covers 7.1 'duplicate': the same report of the same car again -> duplicate:true; any change -> false."""
        self.configure()
        e1 = {"elevator_id": "E1", "time_s": 5, "floor": 0, "queue": []}
        self.assertIs(self.cpp({"cmd": "state", "state": e1})["duplicate"], False)
        self.assertIs(self.cpp({"cmd": "state", "state": e1})["duplicate"], True)
        self.assertIs(self.cpp({"cmd": "state", "state": dict(e1, persons=0)})["duplicate"], False)
        self.assertIs(self.cpp({"cmd": "state", "state": dict(e1, persons=0)})["duplicate"], True)
        # 5 and 5.0 are the same time and floor: still a duplicate after rounding (D16).
        self.assertIs(self.cpp({"cmd": "state", "state": dict(e1, persons=0, time_s=5.0)})["duplicate"], True)
        e2 = {"elevator_id": "E2", "time_s": 5, "floor": 10, "queue": []}
        self.assertIs(self.cpp({"cmd": "state", "state": e2})["duplicate"], False)
        # E1's last report is still the persons=0 one: duplicate although E2 reported in between.
        self.assertIs(self.cpp({"cmd": "state", "state": dict(e1, persons=0)})["duplicate"], True)

    def test_state_older_than_the_last_message_is_rejected_without_change(self) -> None:
        """Covers C9 'messages older than the last one are rejected'; the model must not change."""
        self.configure()
        self.cpp({"cmd": "state", "state": {"elevator_id": "E1", "time_s": 5, "floor": 0, "queue": []}})
        before = self.snapshot()
        reply = self.refused({"cmd": "state", "state": {"elevator_id": "E1", "time_s": 4.999, "floor": 3, "queue": []}})
        self.assertIn("earlier", reply["error"])
        self.assertEqual(self.snapshot(), before)
        # Equal time is not older.
        self.cpp({"cmd": "state", "state": {"elevator_id": "E2", "time_s": 5, "floor": 11, "queue": []}})
        # A new config resets the clock.
        self.configure()
        self.cpp({"cmd": "state", "state": {"elevator_id": "E1", "time_s": 1, "floor": 0, "queue": []}})

    def test_commit_on_unknown_car_or_car_not_serving_the_trip_is_refused_like_python(self) -> None:
        """Covers R71 (K§13.8): the committed car must stop at src and dst; nothing changes on refusal."""
        self.configure()
        before = self.snapshot()
        for elevator_id in ("ZZ", "E2", "e1", ""):
            with self.subTest(elevator_id=elevator_id):
                self.refused({"cmd": "commit", "request": dict(REQ_E1), "elevator_id": elevator_id})
                python = PythonCoreDriver()
                python.configure("cost", example_raw())
                with self.assertRaises(ElevatorError):
                    python.decide(dict(REQ_E1), elevator_id)
        for bad in (5, None, True, ["E1"]):
            with self.subTest(elevator_id=bad):
                self.refused({"cmd": "commit", "request": dict(REQ_E1), "elevator_id": bad})
        self.assertEqual(self.snapshot(), before)
        self.cpp({"cmd": "commit", "request": dict(REQ_E1), "elevator_id": "E1"})
        self.assertEqual(self.snapshot()[0]["waiting"], ["a"])

    def test_choose_does_not_change_the_model(self) -> None:
        """Covers 7.1 'choose: no state change'."""
        self.configure()
        before = self.snapshot()
        first = self.cpp({"cmd": "choose", "request": dict(REQ_E1)})["decision"]
        self.assertEqual(self.cpp({"cmd": "choose", "request": dict(REQ_E1)})["decision"], first)
        self.assertEqual(self.snapshot(), before)

    def test_nul_inside_strings_is_not_truncated(self) -> None:
        """Covers 7.1 / D25: 'snapshot\\u0000x' is not 'snapshot'; 'E1\\u0000x' is not car E1 (Python refuses it)."""
        self.configure()
        with self.subTest(field="cmd"):
            self.refused('{"cmd":"snapshot\\u0000junk"}')
        with self.subTest(field="method"):
            self.refused({"cmd": "config", "method": "cost\u0000x", "config": example_raw()})
        self.configure()
        before = self.snapshot()
        with self.subTest(field="elevator_id"):
            python = PythonCoreDriver()
            python.configure("cost", example_raw())
            with self.assertRaises(ElevatorError):
                python.decide(dict(REQ_E1), "E1\u0000junk")
            self.refused({"cmd": "commit", "request": dict(REQ_E1), "elevator_id": "E1\u0000junk"})
            self.assertEqual(self.snapshot(), before)

    def test_plan_anchor_direction_must_be_exactly_1_or_minus_1(self) -> None:
        """Covers 7.1 plan command input check: direction 1.5 or true is not the integer 1."""
        for direction in (1.5, True, 0, 2, "1"):
            with self.subTest(direction=direction):
                self.refused({"cmd": "plan", "anchor": {"floor": 0, "direction": direction, "stopped": True},
                              "riders": [], "waiting": []})


# ===================================================================================== first_difference


class FirstDifferenceExtraTest(unittest.TestCase):
    """Covers 7.1 equivalence procedure: strict JSON-type comparison (D16 'integers only')."""

    def test_bool_int_float_and_null_are_all_different(self) -> None:
        """Covers D16: True != 1, 1 != 1.0, 0 != None, False != 0.0."""
        for left, right in ((True, 1), (1, 1.0), (True, 1.0), (0, None), (False, 0), (False, 0.0), (1, "1")):
            with self.subTest(left=left, right=right):
                found = first_difference(left, right)
                self.assertIsNotNone(found)
                self.assertIn("types differ", found)
                self.assertIsNotNone(first_difference(right, left))
                self.assertIsNotNone(first_difference({"k": [left]}, {"k": [right]}))

    def test_equal_values_and_key_order(self) -> None:
        """Covers 7.1: key order is ignored; nested equal values give None."""
        left = {"a": 1, "b": [1, {"x": None, "y": [True]}], "c": "s"}
        right = {"c": "s", "b": [1, {"y": [True], "x": None}], "a": 1}
        self.assertIsNone(first_difference(left, right))
        self.assertIsNone(first_difference([], []))
        self.assertIsNone(first_difference({}, {}))

    def test_paths_lengths_and_keys(self) -> None:
        """Covers 7.1 'report field path and both values'."""
        found = first_difference({"cars": [{"cost_ms": 1}, {"cost_ms": 2}]}, {"cars": [{"cost_ms": 1}, {"cost_ms": 3}]})
        self.assertEqual(found, "cars[1].cost_ms: reference=2 candidate=3")
        found = first_difference({"queue": [1, 2]}, {"queue": [1, 2, 3]})
        self.assertIn("queue", found)
        self.assertIn("lengths differ", found)
        found = first_difference({"a": 1}, {"a": 1, "b": 2})
        self.assertIn("keys", found)
        self.assertIn("(root)", first_difference(1, 2))
        self.assertIsNotNone(first_difference([1], (1,)))  # a tuple is not a JSON list

    def test_first_of_several_differences_is_reported(self) -> None:
        """Covers 7.1 'stop at the first difference' (list order)."""
        found = first_difference([0, 1, 2], [9, 1, 9])
        self.assertTrue(found.startswith("[0]:"), found)


class _FakeDriver:
    """In-memory CoreDriver returning fixed values (tests SequenceReplayer without any core)."""

    def __init__(self, tables: Any, decision: dict, snapshot: Any) -> None:
        self._tables, self._decision, self._snapshot = tables, decision, snapshot
        self.calls: list[str] = []

    def configure(self, method: str, raw_config: dict) -> None:
        self.calls.append("configure")

    def state(self, state: dict) -> None:
        self.calls.append("state")

    def decide(self, request: dict, committed: str) -> dict:
        self.calls.append("decide")
        return self._decision

    def snapshot(self) -> Any:
        return self._snapshot

    def tables(self) -> Any:
        return self._tables


class SequenceReplayerExtraTest(unittest.TestCase):
    """Covers 7.1 equivalence procedure and design 5.7 SequenceReplayer contract."""

    LINES = [
        {"type": "config", "method": "cost", "config": {}},
        {"type": "state", "state": {}},
        {"type": "request", "request": {}, "committed": "E1"},
        {"type": "request", "request": {}, "committed": "E1"},
    ]

    def test_difference_in_decision_stops_at_its_line(self) -> None:
        """Covers 7.1: the report gives the line number and stops there."""
        reference = _FakeDriver([1], {"elevator_id": "E1", "cost_ms": 5}, [])
        candidate = _FakeDriver([1], {"elevator_id": "E1", "cost_ms": 5.0}, [])
        report = SequenceReplayer(reference, candidate).replay(self.LINES)
        self.assertFalse(report.ok)
        self.assertEqual((report.steps, report.decisions), (3, 1))
        self.assertIn("line 3 (request) decision", report.first_difference)
        self.assertIn("cost_ms", report.first_difference)
        self.assertEqual(candidate.calls.count("decide"), 1)

    def test_difference_in_tables_and_snapshot(self) -> None:
        """Covers 7.1: tables compared after config; snapshot after every line; None means 'cannot report'."""
        report = SequenceReplayer(_FakeDriver([1], {}, []), _FakeDriver([2], {}, [])).replay(self.LINES)
        self.assertEqual((report.ok, report.steps), (False, 1))
        report = SequenceReplayer(_FakeDriver([1], {}, [1]), _FakeDriver([1], {}, [True])).replay(self.LINES)
        self.assertEqual((report.ok, report.steps), (False, 2))
        self.assertIn("line 2 (state) snapshot", report.first_difference)
        report = SequenceReplayer(_FakeDriver([1], {}, [1]), _FakeDriver(None, {}, None)).replay(self.LINES)
        self.assertEqual(report, ReplayReport(True, 4, 2, None))


# ===================================================================================== codec


def halfway_texts() -> list[str]:
    """Exact decimal midpoints between adjacent doubles near rounding edges (hard cases for strtod)."""
    texts = []
    for value in (0.0005, 0.0015, 1.0005, 2.0005, 4.0005, 123.4565, 999999.9995, 5.5e-4, 0.1, 0.3):
        upper = nextafter(value, 1e300)
        lower = nextafter(value, -1e300)
        for a, b in ((lower, value), (value, upper)):
            texts.append(str((Decimal(a) + Decimal(b)) / 2))
    return texts


def rounding_texts() -> list[str]:
    """Decimal inputs (JSON number texts) whose to_ms is on or near a .5 edge (D16)."""
    texts = {"0", "0.0", "-0.0", "0.0005", "0.0004999", "0.00049999999999999999", "0.00050000000000000001",
             "1e-3", "1E-3", "5e-4", "5E-4", "0.5e-3", "1.0005e3", "100.05e-2", "1.5e2", "2e0", "0.30000000000000004",
             "0.1", "0.2", "0.7", "1.1", "2.675", "1.0005", "1.0015", "1.0025", "8.0005", "1000.0005", "4.35",
             "999999999.9995", "999999999.999", "1000000000", "1e9", "1000000000.0", "12345.6785", "0.0045",
             "0.0055", "0.0065", "0.0115", "0.0285", "1.2345", "2.0004999999999999", "1.00000000000000000000001"}
    texts.update(repr(a + b) for a, b in ((0.1, 0.2), (0.7, 0.1), (1.1, 2.2), (0.0001, 0.0004), (3.3, 0.0005)))
    texts.update(f"{k}.{m:03d}5" for k in (0, 1, 7, 42, 999, 86399) for m in (0, 1, 4, 5, 9, 104, 499, 500, 999))
    texts.update(repr(k / 1000 + 0.0005) for k in range(0, 3000, 7))
    texts.update(halfway_texts())
    return sorted(texts, key=lambda t: (float(t), t))


class CodecExtraTest(CppTestCase):
    """Covers D16 (to_ms identical to Python), D25 / K§2 strict JSON, design 5.9 codec guards."""

    def configure(self, raw: dict | None = None) -> None:
        self.cpp({"cmd": "config", "method": "cost", "config": raw or example_raw()})

    def refused_line(self, line: str) -> dict:
        reply = self.process.call_line(line)
        self.assertIs(reply.get("ok"), False, reply)
        return reply

    def test_state_time_rounding_matches_python_to_ms(self) -> None:
        """Covers D16: for every text, C++ t0_ms == Python to_ms(loads_strict(text)) (state path)."""
        self.configure()
        mismatches = []
        texts = rounding_texts()
        for index, text in enumerate(texts):
            floor = index % 2
            reply = self.process.call_line(
                '{"cmd":"state","state":{"elevator_id":"E1","time_s":' + text + f',"floor":{floor},"queue":[]}}}}')
            expected = to_ms(loads_strict(text, "test"))
            if reply.get("ok") is not True:
                mismatches.append((text, expected, reply))
                continue
            actual = self.cpp({"cmd": "snapshot"})["cars"][0]["t0_ms"]
            if actual != expected:
                mismatches.append((text, expected, actual))
        self.assertGreater(len(texts), 500)
        self.assertEqual(mismatches, [])

    def test_request_time_rounding_matches_python_decision(self) -> None:
        """Covers D16, D1: the C++ decision for a raw-text time_s equals Python's (cost and arrival depend on it)."""
        mismatches = []
        for text in rounding_texts()[::5]:
            self.configure()
            reply = self.process.call_line(
                '{"cmd":"choose","request":{"request_id":"r","time_s":' + text + ',"src":0,"dst":12}}')
            allocator = make_allocator("cost")
            allocator.configure(ConfigValidator().build(example_raw()))
            message = {"request_id": "r", "time_s": loads_strict(text, "test"), "src": 0, "dst": 12}
            expected = allocator.choose(Request.from_wire(message)).to_wire()
            if reply.get("ok") is not True or first_difference(expected, reply["decision"]) is not None:
                mismatches.append((text, expected, reply))
        self.assertEqual(mismatches, [])

    def test_speed_acceleration_door_and_boarding_rounding_tables_match_python(self) -> None:
        """Covers D16: decimal speed/acceleration on .xxx5 edges give identical motion tables (raw JSON text)."""
        values = ["0.0015", "0.0025", "1.0005", "2.0005", "0.1005", "1.2345", "0.30000000000000004", "1e-3",
                  "5E-4", "0.0005", "3.9995", "0.7005", "2.675", "1.1115", "0.2225", "4.0045"]
        template = example_raw()["building"]["elevators"][0]
        for start in range(0, len(values), 8):
            cars = []
            for i, speed in enumerate(values[start:start + 8]):
                accel = values[(start + i + 3) % len(values)]
                car = dict(template, id=f"C{i}")
                car_text = json.dumps(car)
                car_text = car_text.replace('"max_speed_floors_per_s": ' + json.dumps(template["max_speed_floors_per_s"]),
                                            '"max_speed_floors_per_s": ' + speed)
                car_text = car_text.replace('"acceleration_floors_per_s2": ' +
                                            json.dumps(template["acceleration_floors_per_s2"]),
                                            '"acceleration_floors_per_s2": ' + accel)
                car_text = car_text.replace('"door_open_s": ' + json.dumps(template["door_open_s"]),
                                            '"door_open_s": ' + values[(start + i + 5) % len(values)])
                cars.append(car_text)
            raw_text = json.dumps(example_raw()).replace(
                json.dumps(example_raw()["building"]["elevators"]), "[" + ",".join(cars) + "]")
            raw = loads_strict(raw_text, "test")
            with self.subTest(block=start):
                python = PythonCoreDriver()
                python.configure("cost", raw)
                reply = self.process.call_line('{"cmd":"config","method":"cost","config":' + raw_text + "}")
                self.assertIs(reply.get("ok"), True, reply)
                found = first_difference(python.tables(), self.cpp({"cmd": "tables"})["cars"])
                self.assertIsNone(found, found)
                decision = self.cpp({"cmd": "choose", "request": {"request_id": "q", "time_s": 1.0005,
                                                                   "src": 3, "dst": 17}})["decision"]
                expected = python.decide({"request_id": "q", "time_s": 1.0005, "src": 3, "dst": 17}, decision["elevator_id"])
                self.assertIsNone(first_difference(expected, decision))

    def test_nesting_limit_of_32_levels(self) -> None:
        """Covers 5.9 codec guard 'nesting deeper than 32 levels' (levels = nested containers, as in its comment)."""
        self.assertIn("expected an object", self.process.call_line("[" * 32 + "]" * 32).get("error", ""))
        reply = self.refused_line("[" * 33 + "]" * 33)
        self.assertIn("errors", reply, "33 nested levels were accepted")

    def test_very_deep_input_is_refused_without_crash(self) -> None:
        """Covers 5.9 'protects the ESP stack': 200000 open brackets -> error, process alive."""
        for line in ("[" * 200000, '{"a":' * 100000, "[" * 100000 + "]" * 100000):
            with self.subTest(size=len(line)):
                self.assertIn("nesting", self.refused_line(line)["errors"][0])
        self.configure()

    def test_unicode_escapes_round_trip_like_python(self) -> None:
        """Covers D25 / K§2: \\u escapes and pairs decode as Python does; the request_id comes back identical."""
        for request_id in ("caf\u00e9", "\U0001F600", "a/b\\c\"d", "\u0007bell", "tab\there", "\u2028"):
            with self.subTest(request_id=request_id):
                self.configure()
                reply = self.cpp({"cmd": "choose", "request": dict(REQ_E1, request_id=request_id)})
                self.assertEqual(reply["decision"]["request_id"], request_id)

    def test_lone_surrogates_do_not_break_the_python_side(self) -> None:
        """Covers D25 / 5.7: Python accepts a lone surrogate in request_id; the C++ reply must stay readable
        (either an equal request_id or a clean refusal), never undecodable bytes."""
        for request_id in ("\ud800x", "x\udfff", "\udc00\ud800"):
            with self.subTest(request_id=repr(request_id)):
                self.assertEqual(MessageValidator().request(dict(REQ_E1, request_id=request_id),
                                                            ConfigValidator().build(example_raw())), [])
                process = CppCoreProcess(alloc_cli_binary())
                process.start()
                try:
                    process.call({"cmd": "config", "method": "cost", "config": example_raw()})
                    try:
                        reply = process.call({"cmd": "choose", "request": dict(REQ_E1, request_id=request_id)})
                    except UnicodeDecodeError as exc:
                        self.fail(f"alloc_cli wrote invalid UTF-8 for {request_id!r}: {exc}")
                    if reply.get("ok") is True:
                        self.assertEqual(reply["decision"]["request_id"], request_id)
                finally:
                    process.close()

    def test_bom_nan_infinity_duplicates_and_huge_numbers_are_refused_by_both(self) -> None:
        """Covers D25 / K§2: inputs Python's loads_strict refuses are refused by the C++ parser too."""
        self.configure()
        req = '{"request_id":"a","time_s":%s,"src":0,"dst":3}'
        bodies = {
            "BOM": "\ufeff" + req % "0",
            "NaN": req % "NaN",
            "Infinity": req % "Infinity",
            "-Infinity": req % "-Infinity",
            "1e400": req % "1e400",
            "-1e400": req % "-1e400",
            "duplicate key": '{"request_id":"a","time_s":0,"time_s":1,"src":0,"dst":3}',
            "leading zero": req % "01",
            "plus sign": req % "+1",
            "dot only": req % "1.",
            "hex": req % "0x1",
            "single quotes": "{'request_id':'a','time_s':0,'src':0,'dst':3}",
            "trailing comma": '{"request_id":"a","time_s":0,"src":0,"dst":3,}',
            "comment": '{"request_id":"a",/*x*/"time_s":0,"src":0,"dst":3}',
            "bad escape": '{"request_id":"a\\x41","time_s":0,"src":0,"dst":3}',
            "short unicode": '{"request_id":"a\\u12","time_s":0,"src":0,"dst":3}',
            "raw control char": '{"request_id":"a\tb","time_s":0,"src":0,"dst":3}',
            "unterminated": '{"request_id":"a',
            "TRUE": '{"request_id":"a","time_s":0,"src":0,"dst":3,"x":TRUE}',
        }
        for name, body in bodies.items():
            with self.subTest(case=name):
                with self.assertRaises(ElevatorError):
                    loads_strict(body, "test")
                line = '{"cmd":"choose","request":' + body + "}" if name != "BOM" else "\ufeff" + '{"cmd":"snapshot"}'
                reply = self.refused_line(line)
                self.assertIn("invalid JSON", " ".join(reply.get("errors", [])), reply)

    def test_integers_beyond_int64_are_refused_at_the_same_path_as_python(self) -> None:
        """Covers D25 / K§13.6: unbounded Python ints vs int64 C++: same rejected field paths."""
        config = ConfigValidator().build(example_raw())
        for src, dst in ((0, 2**63), (0, 2**64), (-(2**63) - 1, 0), (2**63, 2**63 + 1), (10**30, 3)):
            message = {"request_id": "a", "time_s": 0, "src": src, "dst": dst}
            with self.subTest(src=src, dst=dst):
                python = [issue.path for issue in MessageValidator().request(message, config)]
                self.configure()
                reply = self.process.call_line('{"cmd":"choose","request":' + json.dumps(message) + "}")
                self.assertIs(reply.get("ok"), False, reply)
                self.assertEqual([e.split(": ", 1)[0] for e in reply["errors"]], python)
        # A state floor beyond int64 is not a building floor in either language.
        state = {"elevator_id": "E1", "time_s": 0, "floor": 2**64, "queue": [2**63]}
        python = [issue.path for issue in MessageValidator().state(state, config)]
        reply = self.process.call_line('{"cmd":"state","state":' + json.dumps(state) + "}")
        self.assertEqual([e.split(": ", 1)[0] for e in reply["errors"]], python)


if __name__ == "__main__":
    unittest.main()
