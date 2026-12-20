"""HTTP server of the GUI: static web files and the JSON API of design 7.3 (D27).

Standard library only (``http.server``). The server listens on ``127.0.0.1`` exclusively, so the
simulation is never reachable from the network, and it serves a fixed whitelist of files, so no
request path can read anything else on the disk.
"""

from __future__ import annotations

import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from elevator.errors import ElevatorError, InvalidInputError, UnknownElevatorError
from elevator.gui.session import LiveSession

HOST = "127.0.0.1"  # D27: local only
MAX_BODY_BYTES = 16 * 1024  # API bodies are tiny; anything bigger is refused

# URL path -> (file in web/, content type). Nothing outside this table is ever read.
STATIC_FILES: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/index.html": ("index.html", "text/html; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
}


class ApiError(Exception):
    """An HTTP error answer: status code and message, sent as ``{"error": message}``."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class ApiHandler(BaseHTTPRequestHandler):
    """Routes of design 7.3. One instance per HTTP request (``http.server`` design)."""

    # Set on a subclass by ``GuiServer`` so that each server has its own session and folder.
    session: LiveSession
    web_dir: Path

    server_version = "ElevatorGUI/1.0"

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in STATIC_FILES:
            self._send_static(*STATIC_FILES[path])
        elif path == "/api/state":
            self._send_json(HTTPStatus.OK, self.session.latest_snapshot())
        elif path == "/api/options":
            self._send_json(HTTPStatus.OK, self.session.options())
        elif path == "/api/results":
            self._handle(self._results)
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"not found: {path}"})

    def do_POST(self) -> None:
        routes = {
            "/api/request": self._request,
            "/api/control": self._control,
            "/api/hold_door": self._hold_door,
            "/api/reset": self._reset,
        }
        route = routes.get(self.path.split("?", 1)[0])
        if route is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"not found: {self.path}"})
        else:
            self._handle(lambda: route(self._read_json_object()))

    # ----- routes (each returns the JSON body of a 200 answer) -----

    def _results(self) -> dict:
        summary = self.session.results()
        if summary is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "run compare first")
        return summary

    def _request(self, body: dict) -> dict:
        return {"request_id": self.session.submit(body.get("src"), body.get("dst"))}

    def _control(self, body: dict) -> dict:
        self.session.control(str(body.get("action")), body.get("speed"))
        return {"ok": True}

    def _hold_door(self, body: dict) -> dict:
        return {"ok": True, "message": self.session.hold_door(str(body.get("elevator_id")))}

    def _reset(self, body: dict) -> dict:
        self.session.reset(str(body.get("method")), str(body.get("scenario")))
        return {"ok": True}

    # ----- helpers -----

    def _handle(self, route: Callable[[], object]) -> None:
        """Run a route and turn the project's errors into JSON answers (D25: the run continues)."""
        try:
            self._send_json(HTTPStatus.OK, route())
        except ApiError as exc:
            self._send_json(exc.status, {"error": exc.message})
        except InvalidInputError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "; ".join(exc.lines())})
        except (ValueError, UnknownElevatorError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except ElevatorError as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def _read_json_object(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"body larger than {MAX_BODY_BYTES} bytes")
        try:
            body = json.loads(self.rfile.read(length) or b"null")
        except ValueError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"body is not valid JSON: {exc}") from exc
        if not isinstance(body, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "body must be a JSON object")
        return body

    def _send_static(self, name: str, content_type: str) -> None:
        try:
            data = (self.web_dir / name).read_bytes()
        except OSError:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"missing web file {name}"})
            return
        self._send(HTTPStatus.OK, data, content_type)

    def _send_json(self, status: HTTPStatus, body: object) -> None:
        self._send(status, json.dumps(body).encode("utf-8"), "application/json")

    def _send(self, status: HTTPStatus, data: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        # The state changes 5 times per second: the browser must never show a cached copy.
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Log only failed requests: the browser polls ``/api/state`` 5 times per second (D13),
        and one line per poll would hide the useful messages in the terminal."""
        if isinstance(code, HTTPStatus):
            code = code.value
        if str(code).isdigit() and int(code) < 400:
            return
        super().log_request(code, size)


class GuiServer:
    """``ThreadingHTTPServer`` on ``127.0.0.1`` serving the API and the files of ``web/``."""

    def __init__(self, session: LiveSession, web_dir: Path, port: int) -> None:
        # A subclass per server holds the session: http.server creates handlers by class, not instance.
        handler = type("BoundApiHandler", (ApiHandler,), {"session": session, "web_dir": web_dir})
        self._httpd = ThreadingHTTPServer((HOST, port), handler)
        self._httpd.daemon_threads = True  # open browser connections never block the shutdown
        self._serving = threading.Event()

    @property
    def address(self) -> tuple[str, int]:
        """``(host, port)`` actually bound (useful with port 0, an ephemeral port chosen by the OS)."""
        host, port = self._httpd.server_address[:2]
        return str(host), int(port)

    def serve_forever(self) -> None:
        self._serving.set()
        try:
            self._httpd.serve_forever(poll_interval=0.2)
        finally:
            self._serving.clear()

    def start_in_thread(self) -> threading.Thread:
        """Serve in a background thread (tests); stop with ``shutdown``."""
        self._serving.set()  # before the thread starts, so an early shutdown() still stops it
        thread = threading.Thread(target=self.serve_forever, name="gui-server", daemon=True)
        thread.start()
        return thread

    def shutdown(self) -> None:
        """Stop ``serve_forever`` (if running) and release the port."""
        # http.server's shutdown() waits for serve_forever to end: calling it when the loop is not
        # running (e.g. after Ctrl+C stopped it) would block forever.
        if self._serving.is_set():
            self._httpd.shutdown()
        self._httpd.server_close()
