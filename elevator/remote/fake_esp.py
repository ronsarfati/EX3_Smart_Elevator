"""Fake ESP: the ESP HTTP API served on the PC by the real C++ core (design 5.7, 7.2, D29, C7).

``FakeEspServer`` is a standard-library HTTP server whose only job is transport: every HTTP request is
passed unchanged to ``alloc_cli``'s ``http`` command, i.e. to the same ``HttpRouter`` -> ``Controller``
-> allocator code that runs on the ESP32. The link client (``HttpEspLink``), the protocol and the
fallback (D10) can therefore be tested without the board, with the exact C++ and JSON code.

Two options imitate a failing board, for the fallback tests and the demo:
- ``delay_ms``: every reply is sent this many ms late (the request is processed first, as on a slow link);
- ``stop_after``: once that many ``/request`` have been answered, every new connection is closed
  without any reply (as when the board is unplugged).
"""

from __future__ import annotations

import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from elevator.errors import CppCoreError
from elevator.remote.cpp_process import CppCoreProcess

DEFAULT_HOST = "127.0.0.1"  # PC only: nobody else on the network can reach the fake board (design 7.2)
DEFAULT_PORT = 8080

# Bodies are forwarded to the router, which answers 413 above its own limit (8 KB, JsonCodec::kMaxBodyBytes).
# This larger cap only stops a client from making the PC read an arbitrarily large body into memory.
MAX_READ_BYTES = 64 * 1024

JSON_TYPE = "application/json"
SHUTDOWN_POLL_S = 0.05


class FakeEspServer:
    """ESP HTTP API on the PC, forwarding to a running ``CppCoreProcess`` (not owned: the caller closes it)."""

    def __init__(
        self,
        core: CppCoreProcess,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        delay_ms: int = 0,
        stop_after: int | None = None,
        verbose: bool = False,
    ) -> None:
        if delay_ms < 0:
            raise ValueError(f"delay_ms must be >= 0, got {delay_ms}")
        if stop_after is not None and stop_after < 0:
            raise ValueError(f"stop_after must be >= 0, got {stop_after}")
        self._core = core
        self._delay_s = delay_ms / 1000.0
        self._stop_after = stop_after
        self._verbose = verbose
        self._answered_requests = 0
        self._lock = threading.Lock()  # protects the counter: ThreadingHTTPServer uses one thread per request
        self._thread: threading.Thread | None = None
        self._serving = False
        # Binding happens here, so a busy port is reported (OSError) before anything is printed.
        self._httpd = ThreadingHTTPServer((host, port), _make_handler(self))

    @property
    def address(self) -> tuple[str, int]:
        """Host and port actually bound (the port is chosen by the system when 0 was given)."""
        host, port = self._httpd.server_address[:2]
        return str(host), int(port)

    def start_in_thread(self) -> tuple[str, int]:
        """Serve in a daemon thread (tests, or a caller with its own main loop); returns the address."""
        if self._thread is None:
            self._thread = threading.Thread(target=self.serve_forever, name="fake-esp", daemon=True)
            self._thread.start()
        return self.address

    def serve_forever(self) -> None:
        """Serve until ``shutdown`` (blocking)."""
        self._serving = True
        try:
            # A short poll interval makes ``shutdown`` return quickly (the default 0.5 s slows the tests).
            self._httpd.serve_forever(poll_interval=SHUTDOWN_POLL_S)
        finally:
            self._serving = False

    def shutdown(self) -> None:
        """Stop serving and release the port (the C++ process stays with its owner)."""
        if self._serving:
            self._httpd.shutdown()  # waits for serve_forever to return; must not be called from a handler
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    # ----- used by the request handler -----

    def is_silent(self) -> bool:
        """True once ``stop_after`` requests have been answered: the board is "unplugged"."""
        with self._lock:
            return self._stop_after is not None and self._answered_requests >= self._stop_after

    def forward(self, method: str, raw_path: str, body: str) -> tuple[int, str]:
        """Pass one HTTP request to the C++ router and return its ``(status, JSON text)``."""
        parts = urllib.parse.urlsplit(raw_path)
        try:
            status, text = self._core.http(method, parts.path, parts.query, body)
        except CppCoreError as exc:
            # The C++ process is broken: a real server error, reported to the client and on stderr.
            print(f"fake ESP: C++ core error: {exc}", file=sys.stderr)
            return 500, '{"ok":false,"error":"internal error of the C++ core"}'
        if parts.path == "/request":
            with self._lock:
                self._answered_requests += 1
        return status, text

    def delay(self) -> None:
        if self._delay_s > 0:
            time.sleep(self._delay_s)

    def log(self, message: str) -> None:
        if self._verbose:
            print(f"fake ESP: {message}", file=sys.stderr, flush=True)


def _make_handler(server: FakeEspServer) -> type[BaseHTTPRequestHandler]:
    """Handler class bound to one ``FakeEspServer`` (``http.server`` creates one handler per request)."""

    class FakeEspHandler(BaseHTTPRequestHandler):
        server_version = "FakeESP/1.0"

        def do_GET(self) -> None:  # noqa: N802 (name imposed by http.server)
            self._handle("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

        def do_PUT(self) -> None:  # noqa: N802  (forwarded so the router answers 405, as the board does)
            self._handle("PUT")

        def do_DELETE(self) -> None:  # noqa: N802
            self._handle("DELETE")

        def _handle(self, method: str) -> None:
            if server.is_silent():
                # Imitates an unplugged board: no status line at all, the client sees a closed connection.
                self.close_connection = True
                server.log(f"{method} {self.path}: silent (stop_after reached), connection closed")
                return
            body = self._read_body()
            if body is None:
                return
            started = time.perf_counter()
            status, text = server.forward(method, self.path, body)
            compute_ms = (time.perf_counter() - started) * 1000.0
            server.delay()
            server.log(f"{method} {self.path} -> {status} ({compute_ms:.1f} ms in the C++ core)")
            self._send(status, text)

        def _read_body(self) -> str | None:
            """The request body as text; ``None`` after an error reply (bad length, too large, not UTF-8)."""
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._send(400, '{"ok":false,"error":"invalid Content-Length"}')
                return None
            if length < 0 or length > MAX_READ_BYTES:
                self._send(413, '{"ok":false,"error":"body too large"}')
                return None
            raw = self.rfile.read(length) if length else b""
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                self._send(400, '{"ok":false,"error":"body is not valid UTF-8"}')
                return None

        def _send(self, status: int, text: str) -> None:
            data = text.encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", JSON_TYPE)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                # Expected with delay_ms: the client gave up (timeout) before the late reply was written.
                server.log(f"client closed the connection before the reply to {self.path}")

        def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
            # The access line is already printed by ``_handle`` (with the C++ compute time).
            pass

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 (signature of http.server)
            # Other messages of http.server (e.g. a malformed request line) go to the same log.
            server.log(format % args)

    return FakeEspHandler
