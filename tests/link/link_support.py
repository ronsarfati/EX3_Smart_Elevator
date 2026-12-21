"""Shared helpers of the link tests. Not a test module (no ``test_`` prefix).

``FakeEspCase`` starts, per test, one ``alloc_cli`` process and one ``FakeEspServer`` on an ephemeral port
of 127.0.0.1, and stops both (by their own handles) at the end of the test. Without a C++ compiler the
tests are skipped with the reason of ``tests.equivalence.cpp_support`` (D29).
"""

from __future__ import annotations

import http.client
import json
import unittest
from typing import Any

from elevator.remote.cpp_process import CppCoreProcess
from elevator.remote.fake_esp import FakeEspServer
from tests import EXAMPLE_CONFIG
from tests.equivalence.cpp_support import alloc_cli_binary

EXAMPLE_TEXT = EXAMPLE_CONFIG.read_text(encoding="utf-8")


class FakeEspCase(unittest.TestCase):
    """Gives each test a fresh fake ESP (``self.fake``, ``self.host``, ``self.port``)."""

    def start_fake(self, delay_ms: int = 0, stop_after: int | None = None) -> FakeEspServer:
        core = CppCoreProcess(alloc_cli_binary())
        core.start()
        self.addCleanup(core.close)  # cleanups run last-in first-out: the server stops before its core
        fake = FakeEspServer(core, "127.0.0.1", 0, delay_ms=delay_ms, stop_after=stop_after)
        self.host, self.port = fake.start_in_thread()
        self.addCleanup(fake.shutdown)
        self.fake = fake
        return fake

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    def http(self, method: str, path: str, body: str | bytes | None = None, timeout: float = 5.0) -> tuple[int, Any]:
        """One raw HTTP exchange; returns (status, parsed JSON body)."""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            headers = {"Content-Type": "application/json"} if body is not None else {}
            connection.request(method, path, body=body, headers=headers)
            answer = connection.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            connection.close()

    def post(self, path: str, payload: Any) -> tuple[int, Any]:
        return self.http("POST", path, json.dumps(payload))

    def configure(self, method: str = "cost") -> None:
        status, body = self.http("POST", f"/config?method={method}", EXAMPLE_TEXT)
        self.assertEqual(status, 200, body)

    def status(self) -> dict:
        status, body = self.http("GET", "/status")
        self.assertEqual(status, 200, body)
        return body
