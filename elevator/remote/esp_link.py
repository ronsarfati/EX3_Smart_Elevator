"""HTTP client of the ESP API (design 5.7, 7.2, D10, D11), standard library only (``urllib.request``).

The same client talks to the real board (``192.168.4.1``, its own WiFi access point) and to the fake ESP
(``127.0.0.1:8080``). The bodies are the contract objects exactly, without any envelope (D11).

Failure rule (D10): each exchange waits at most ``timeout_s``; a timeout or a lost connection is retried
``retries`` times (default: once), then ``EspLinkError`` is raised. An HTTP error status or an unreadable
body is a real answer, not a lost one, so it is not retried (the same message would get the same answer).
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from elevator.domain.messages import ElevatorState, Request
from elevator.errors import EspLinkError, InvalidResponseError

DEFAULT_TIMEOUT_S = 1.0  # D10: "no valid answer after 1 s"
DEFAULT_RETRIES = 1  # D10: "plus one retry"
JSON_TYPE = "application/json"


def normalize_address(address: str) -> str:
    """``"192.168.4.1"`` -> ``"http://192.168.4.1"``; ``"127.0.0.1:8080"`` and full ``http://`` URLs are kept.

    ``ValueError`` for an empty address, another scheme, or a path / query (the routes are fixed).
    """
    text = address.strip()
    if not text:
        raise ValueError("the ESP address is empty")
    if "://" not in text:
        text = "http://" + text
    parts = urllib.parse.urlsplit(text)
    if parts.scheme != "http":
        raise ValueError(f"the ESP address must use http, got '{address}'")
    if not parts.hostname:
        raise ValueError(f"the ESP address has no host: '{address}'")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError(f"the ESP address must be a host or host:port, got '{address}'")
    try:
        parts.port  # noqa: B018 (urlsplit checks the port only when it is read)
    except ValueError as exc:
        raise ValueError(f"invalid port in the ESP address '{address}'") from exc
    return f"http://{parts.netloc}"


class HttpEspLink:
    """One ESP (or fake ESP); every method is one HTTP exchange (with the retry rule above)."""

    def __init__(self, address: str, timeout_s: float = DEFAULT_TIMEOUT_S, retries: int = DEFAULT_RETRIES) -> None:
        if timeout_s <= 0:
            raise ValueError(f"timeout_s must be > 0, got {timeout_s}")
        if retries < 0:
            raise ValueError(f"retries must be >= 0, got {retries}")
        self._base_url = normalize_address(address)
        self._timeout_s = timeout_s
        self._retries = retries
        # No proxy, whatever the environment says: the board is on a local network that a proxy cannot reach.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @property
    def base_url(self) -> str:
        return self._base_url

    def post_config(self, raw_config: dict, method: str) -> None:
        """``POST /config?method=M``: full reset of the ESP with this configuration and method."""
        query = urllib.parse.urlencode({"method": method})
        reply, _ = self._exchange("POST", f"/config?{query}", raw_config)
        if reply.get("ok") is not True:
            raise InvalidResponseError(f"POST /config: unexpected reply {reply}")

    def post_request(self, request: Request) -> tuple[dict, float]:
        """``POST /request``: the reply body (to be checked as a ``Response``) and the round trip in ms.

        The round trip is the whole time the caller waited, retries included, since that is the time the
        simulation was blocked (D10 target: < 500 ms).
        """
        return self._exchange("POST", "/request", request.to_wire())

    def post_state(self, state: ElevatorState) -> None:
        """``POST /state``: one contract ``ElevatorState``."""
        reply, _ = self._exchange("POST", "/state", state.to_wire())
        if reply.get("ok") is not True:
            raise InvalidResponseError(f"POST /state: unexpected reply {reply}")

    def get_status(self) -> dict:
        """``GET /status``: counters and last decision of the ESP."""
        reply, _ = self._exchange("GET", "/status", None)
        return reply

    def _exchange(self, method: str, route: str, payload: Any) -> tuple[dict, float]:
        """Send one request (with retries on timeout / lost connection); returns (JSON object, elapsed ms)."""
        data = None if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
        label = f"{method} {route.split('?')[0]}"
        started = time.perf_counter()
        last_failure = ""
        for _attempt in range(self._retries + 1):
            request = urllib.request.Request(self._base_url + route, data=data, method=method)
            if data is not None:
                request.add_header("Content-Type", JSON_TYPE)
            try:
                with self._opener.open(request, timeout=self._timeout_s) as answer:
                    text = answer.read()
            except urllib.error.HTTPError as exc:
                # A status other than 2xx is the board's real answer: not retried (see module docstring).
                with exc:  # the error carries the open reply: close it once its body is read
                    detail = exc.read().decode("utf-8", errors="replace")
                raise EspLinkError(f"{label}: HTTP {exc.code} {detail}") from exc
            except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
                # Timeout, refused or closed connection: the message may be lost, so it is sent again.
                last_failure = str(getattr(exc, "reason", exc)) or type(exc).__name__
                continue
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return self._parse(label, text), elapsed_ms
        attempts = self._retries + 1
        raise EspLinkError(f"{label}: no answer from {self._base_url} after {attempts} attempt(s) ({last_failure})")

    @staticmethod
    def _parse(label: str, text: bytes) -> dict:
        try:
            value = json.loads(text.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise InvalidResponseError(f"{label}: reply is not JSON ({exc}): {text[:200]!r}") from exc
        if not isinstance(value, dict):
            raise InvalidResponseError(f"{label}: reply is not a JSON object: {text[:200]!r}")
        return value
