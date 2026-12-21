"""Build and drive the C++ allocation core on the PC (design 5.7, 7.1, D29).

``CppBuilder`` compiles ``build/alloc_cli`` from ``cpp/`` when it is missing or older than a source file;
``CppCoreProcess`` keeps one ``alloc_cli`` process alive and exchanges one JSON line per call with it.
Standard library only (D26): ``subprocess`` and ``json``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import IO, Any

from elevator.errors import CppCoreError

# Compilers tried in this order when none is given (design 5.7).
COMPILER_CANDIDATES = ("clang++", "c++", "g++")

# Same flags as the build command of design section 3. -ffp-contract=off forbids fused multiply-add,
# so the motion tables are computed exactly like Python (D16). -fno-exceptions and -fno-rtti enforce the
# rule "errors are returned as values", so the code also builds with any ESP32 Arduino setting.
CXX_FLAGS = ("-std=c++17", "-O2", "-Wall", "-Wextra", "-ffp-contract=off", "-fno-exceptions", "-fno-rtti")

# A healthy alloc_cli answers in milliseconds; this only stops a test from hanging on a stuck process.
CLOSE_TIMEOUT_S = 5.0


class CppBuilder:
    """Finds a C++ compiler and (re)builds ``build/alloc_cli`` when needed."""

    def __init__(self, repo_root: Path, compiler: str | None = None) -> None:
        self._root = repo_root
        self._compiler = compiler
        self._binary = repo_root / "build" / "alloc_cli"

    @property
    def binary(self) -> Path:
        return self._binary

    def find_compiler(self) -> str | None:
        """The given compiler, else ``$CXX``, else the first working one of ``COMPILER_CANDIDATES``.

        A candidate must answer ``--version``: on macOS ``/usr/bin/clang++`` exists even without the
        developer tools and only prints an installation prompt, which must count as "no compiler" (D29).
        """
        if self._compiler is not None:
            names: tuple[str, ...] = (self._compiler,)
        elif os.environ.get("CXX"):
            names = (os.environ["CXX"],)
        else:
            names = COMPILER_CANDIDATES
        for name in names:
            path = shutil.which(name)
            if path is not None and self._answers_version(path):
                return path
        return None

    def sources(self) -> list[Path]:
        """Every file the binary depends on (a change in any of them triggers a rebuild)."""
        cpp = self._root / "cpp"
        files = sorted((cpp / "ElevatorCore" / "src").glob("*.[ch]*"))
        files += [cpp / "tools" / "alloc_cli.cpp", cpp / "third_party" / "ArduinoJson.h"]
        return files

    def build_command(self, compiler: str, output: Path) -> list[str]:
        """The compile command of design section 3 (printed in error messages, so it can be rerun by hand)."""
        cpp = self._root / "cpp"
        units = sorted(str(p) for p in (cpp / "ElevatorCore" / "src").glob("*.cpp"))
        return [
            compiler,
            *CXX_FLAGS,
            "-I",
            str(cpp / "ElevatorCore" / "src"),
            "-I",
            str(cpp / "third_party"),
            *units,
            str(cpp / "tools" / "alloc_cli.cpp"),
            "-o",
            str(output),
        ]

    def ensure_built(self) -> Path:
        """Path of an up-to-date ``alloc_cli``; compiles it first if needed. Raises ``CppCoreError``."""
        if self._is_up_to_date():
            return self._binary
        compiler = self.find_compiler()
        if compiler is None:
            raise CppCoreError(
                "no C++ compiler found (tried $CXX, " + ", ".join(COMPILER_CANDIDATES) + "); install clang++ or g++"
            )
        self._binary.parent.mkdir(parents=True, exist_ok=True)
        # Compile to a temporary name, then rename: a half-written binary is never left behind.
        temporary = self._binary.with_name(self._binary.name + ".tmp")
        command = self.build_command(compiler, temporary)
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            temporary.unlink(missing_ok=True)
            raise CppCoreError(f"C++ build failed ({' '.join(command)}):\n{result.stderr.strip()}")
        os.replace(temporary, self._binary)
        return self._binary

    def _is_up_to_date(self) -> bool:
        if not self._binary.exists():
            return False
        built = self._binary.stat().st_mtime
        return all(source.stat().st_mtime <= built for source in self.sources())

    @staticmethod
    def _answers_version(path: str) -> bool:
        try:
            result = subprocess.run([path, "--version"], capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0


class CppCoreProcess:
    """One running ``alloc_cli``; ``call`` sends one command and returns its reply (one call at a time)."""

    def __init__(self, binary: Path) -> None:
        self._binary = binary
        self._process: subprocess.Popen[str] | None = None
        self._stderr: IO[str] | None = None
        # The GUI and the fake ESP may call from several threads; the protocol is strictly one line in,
        # one line out, so calls must not interleave.
        self._lock = threading.Lock()

    def start(self) -> None:
        """Start the process (no effect if it is already running)."""
        if self._process is not None and self._process.poll() is None:
            return
        # stderr goes to a temporary file, not a pipe: nobody reads it while the process runs, and a full
        # pipe would block the process. It is read only to explain a crash.
        self._stderr = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
        try:
            self._process = subprocess.Popen(
                [str(self._binary)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._stderr,
                text=True,
                encoding="utf-8",
                bufsize=1,  # line buffered: each command is sent as soon as it is written
            )
        except OSError as exc:
            # No process will ever write to the temporary file: release it now instead of leaking it.
            self._stderr.close()
            self._stderr = None
            raise CppCoreError(f"cannot start {self._binary}: {exc}") from exc

    def call(self, command: dict[str, Any]) -> dict[str, Any]:
        """Send ``command`` (one JSON object) and return the reply object (``ok`` true or false)."""
        return self.call_line(json.dumps(command, separators=(",", ":")))

    def http(self, method: str, path: str, query: str, body: str) -> tuple[int, str]:
        """One HTTP request through the C++ ``HttpRouter`` (fake ESP, design 7.1): ``(status, reply text)``."""
        reply = self.call({"cmd": "http", "method": method, "path": path, "query": query, "body": body})
        status, text = reply.get("status"), reply.get("body")
        if reply.get("ok") is not True or type(status) is not int or not isinstance(text, str):
            raise CppCoreError(f"alloc_cli refused the http command: {reply}")
        return status, text

    def call_line(self, line: str) -> dict[str, Any]:
        """Send one raw text line (used to test the C++ strict JSON parser with invalid input)."""
        if "\n" in line or "\r" in line:
            raise ValueError("a command must fit on one line")
        with self._lock:
            process = self._running()
            assert process.stdin is not None and process.stdout is not None
            try:
                process.stdin.write(line + "\n")
                process.stdin.flush()
                reply = process.stdout.readline()
            except (BrokenPipeError, OSError) as exc:
                raise self._died(f"pipe error: {exc}") from exc
            except UnicodeDecodeError as exc:
                # Bytes that are not UTF-8 are a broken reply, reported like any other (design 5.7).
                raise CppCoreError(f"alloc_cli wrote bytes that are not UTF-8: {exc}") from exc
            if not reply:
                raise self._died("no reply")
        try:
            value = json.loads(reply)
        except json.JSONDecodeError as exc:
            raise CppCoreError(f"alloc_cli wrote invalid JSON ({exc}): {reply!r}") from exc
        if not isinstance(value, dict):
            raise CppCoreError(f"alloc_cli reply is not an object: {reply!r}")
        return value

    def close(self) -> None:
        """Ask the process to quit, then wait (kill it if it does not stop); always releases every pipe."""
        with self._lock:
            process, self._process = self._process, None
            try:
                if process is not None:
                    self._stop(process)
            finally:
                if self._stderr is not None:
                    self._stderr.close()
                    self._stderr = None

    @staticmethod
    def _stop(process: subprocess.Popen[str]) -> None:
        """Send ``quit`` to a live process, close its pipes, then wait for it (or kill it after the timeout)."""
        try:
            if process.poll() is None and process.stdin is not None:
                try:
                    process.stdin.write('{"cmd":"quit"}\n')
                    process.stdin.flush()
                except OSError:
                    pass  # the process is exiting on its own; wait() below collects it either way
        finally:
            # Closing stdin is also what tells a live process to stop reading. A pipe to a dead process may
            # still hold unsent bytes, so close() raises BrokenPipeError while flushing; the file descriptor
            # is released anyway, and nothing more can be delivered, so that error is expected and dropped.
            for stream in (process.stdin, process.stdout):
                CppCoreProcess._close_quietly(stream)
        try:
            process.wait(timeout=CLOSE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    @staticmethod
    def _close_quietly(stream: IO[str] | None) -> None:
        """Close a pipe whose other end may already be gone (see ``_stop``)."""
        if stream is None:
            return
        try:
            stream.close()
        except OSError:
            pass

    def __enter__(self) -> CppCoreProcess:
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _running(self) -> subprocess.Popen[str]:
        if self._process is None:
            raise CppCoreError("alloc_cli is not started (call start() first)")
        return self._process

    def _died(self, reason: str) -> CppCoreError:
        """Error describing why the process stopped answering, with the end of its stderr."""
        process = self._running()
        try:
            code = process.wait(timeout=CLOSE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            process.kill()  # alive but closed its output: unusable, so stop it
            code = process.wait()
        details = ""
        if self._stderr is not None:
            self._stderr.seek(0)
            details = self._stderr.read()[-2000:].strip()
        return CppCoreError(f"alloc_cli stopped ({reason}, exit code {code}): {details or 'no message'}")
