"""Live simulation behind the GUI (design 5.8, 6.5, D10, D13).

``LiveSession`` is an *active object*: one background thread owns the engine and the allocator, and
is the only thread that ever touches them. The HTTP threads never call the engine directly; they
put commands in a queue and read the latest published snapshot, a plain dictionary rebuilt about
20 times per second. This avoids locks inside the simulator, and a slow allocator (the ESP)
only slows this thread, never the web server (D10).
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Callable, TypeVar

from elevator.core.allocators import Allocator
from elevator.domain.messages import Request
from elevator.errors import ElevatorError, InvalidInputError, SimulationError, ValidationIssue
from elevator.files.message_validator import MessageValidator
from elevator.gui.scenarios import ScenarioCatalog
from elevator.gui.snapshot import LiveMetrics, building_dict, cars_and_waiting, decision_dict, row_dict
from elevator.remote.esp_allocator import EspAllocator
from elevator.sim.engine import SimulationEngine
from elevator.timeutil import seconds

TICK_S = 0.05  # loop period: about 20 snapshots per second (design 10)
MAX_STEP_MS = 200  # a late tick never advances more than 200 ms of wall time (design 5.8)
SPEEDS = (1, 5, 20)  # playback speeds offered by the GUI (D10)
METHODS = ("cost", "round_robin", "nearest")
COMMAND_TIMEOUT_S = 5.0  # an HTTP thread waits at most this long for a command needing an answer
LIVE_PREFIX = "W"  # IDs of requests typed in the GUI: W1, W2, ... (design 5.8)

T = TypeVar("T")
Command = Callable[[], None]


class LiveSession:
    """Runs one simulation in real time, scaled by the playback speed."""

    def __init__(
        self,
        engine: SimulationEngine,
        allocator: Allocator,
        results_path: Path,
        catalog: ScenarioCatalog | None = None,
        scenario: str = "",
    ) -> None:
        self._engine = engine
        self._allocator = allocator
        # Never changes, even on restart (same file), so the HTTP threads may read it directly.
        self._config = engine.config
        self._results_path = results_path
        self._catalog = catalog  # None: the "restart" command is not available
        self._scenario = scenario
        self._validator = MessageValidator()
        self._commands: queue.Queue[Command] = queue.Queue()
        self._lock = threading.Lock()  # protects the fields shared with the HTTP threads below
        self._playing = True
        self._speed = 1
        self._used_ids = {p.passenger_id for p in engine.passengers}
        self._next_live = 1
        self._error: str | None = None
        self._metrics = LiveMetrics()
        self._snapshot: dict = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._publish()

    @classmethod
    def from_catalog(cls, catalog: ScenarioCatalog, method: str, scenario: str, results_path: Path) -> LiveSession:
        """Session whose first run is ``scenario`` with ``method``, and which can be restarted."""
        engine, allocator = catalog.build(method, scenario)
        return cls(engine, allocator, results_path, catalog, scenario)

    # ----- life cycle -----

    def start(self) -> None:
        """Start the simulation thread (daemon: it never keeps the program alive on Ctrl+C)."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="live-session", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    # ----- API used by the HTTP threads -----

    def latest_snapshot(self) -> dict:
        """The last published snapshot (design 7.3). It is never modified after publication.

        ``waiting_for_esp`` is read live: while the ESP computes, the loop thread is blocked in the
        allocator and publishes nothing, so only the HTTP thread can tell the browser it is waiting.
        """
        with self._lock:
            snapshot = self._snapshot
        allocator = self._allocator  # one reference read: safe even if the loop thread swaps it
        if isinstance(allocator, EspAllocator) and allocator.pending_request_id is not None:
            return {**snapshot, "waiting_for_esp": True}
        return snapshot

    def options(self) -> dict:
        """Choices offered by the start/restart panel of the GUI."""
        scenarios = self._catalog.scenarios() if self._catalog else []
        return {
            "methods": list(METHODS),
            "speeds": list(SPEEDS),
            "scenarios": [{"name": s.name, "label": s.label} for s in scenarios],
            "can_reset": self._catalog is not None,
        }

    def submit(self, src: int, dst: int) -> str:
        """A destination entered on the GUI keypad (R27, R29); returns the new request ID.

        The values come straight from the browser's JSON, so their types are checked too
        (``MessageValidator.request``: integers, ``src != dst``, servable trip, K§13.6).
        ``InvalidInputError`` lists the problems; the run continues (D25).
        """
        # The ID and time are filled by the session, so placeholders are enough to validate the entry.
        issues = self._validator.request({"request_id": LIVE_PREFIX, "time_s": 0, "src": src, "dst": dst}, self._config)
        if issues:
            raise InvalidInputError(issues)
        with self._lock:
            # Reserved only once the entry is valid, so rejected entries do not use up numbers.
            request_id = self._new_request_id()
            self._used_ids.add(request_id)
        self._commands.put(lambda: self._add_live_request(request_id, src, dst))
        return request_id

    def control(self, action: str, speed: int | None = None) -> None:
        """``play``, ``pause`` or ``speed`` (1, 5 or 20); ``ValueError`` otherwise."""
        with self._lock:
            if action == "play":
                self._playing = True
            elif action == "pause":
                self._playing = False
            elif action == "speed":
                # bool is a subclass of int in Python: reject ``true`` explicitly.
                if isinstance(speed, bool) or speed not in SPEEDS:
                    raise ValueError(f"speed must be one of {list(SPEEDS)}, got {speed!r}")
                self._speed = speed
            else:
                raise ValueError(f"unknown action {action!r} (expected play, pause or speed)")

    def hold_door(self, elevator_id: str) -> str:
        """D9 "door blocked" button; returns the engine's message (doors held, or nothing to do).

        ``UnknownElevatorError`` for an unknown car (checked here, in the caller's thread, because
        the configuration never changes).
        """
        self._config.index_of(elevator_id)
        return self._call(lambda: self._engine.hold_door(elevator_id))

    def reset(self, method: str, scenario: str) -> None:
        """Restart from time 0 with another method and/or scenario (GUI start panel)."""
        if self._catalog is None:
            raise InvalidInputError([ValidationIssue("reset", "this session cannot be restarted")])
        if method not in METHODS:
            raise InvalidInputError([ValidationIssue("method", f"must be one of {list(METHODS)}, got {method!r}")])
        catalog = self._catalog
        # Built in the loop thread: with --esp, building the engine sends POST /config, which must not
        # overtake a state report of the old run still being sent by the loop thread to the same ESP.
        self._call(lambda: self._swap(*catalog.build(method, scenario), scenario))

    def results(self) -> dict | None:
        """``summary.json`` of ``compare`` (chart data), or ``None`` when it does not exist yet."""
        if not self._results_path.is_file():
            return None
        try:
            return json.loads(self._results_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise InvalidInputError([ValidationIssue(str(self._results_path), f"not valid JSON: {exc}")]) from exc

    # ----- loop thread -----

    def _loop(self) -> None:
        """Every 50 ms: run the queued commands, advance the clock if playing, publish (design 5.8)."""
        last = time.monotonic()
        while not self._stop.is_set():
            now = time.monotonic()
            wall_ms = min((now - last) * 1000.0, MAX_STEP_MS)
            last = now
            try:
                self._drain_commands()
                with self._lock:
                    step_ms = int(wall_ms * self._speed) if self._playing and self._error is None else 0
                if step_ms > 0:
                    self._engine.run_until(self._engine.now_ms + step_ms)
            except ElevatorError as exc:
                # A broken invariant is a bug: stop the clock and show it instead of hiding it (D25).
                self._fail(exc)
            self._publish()
            self._stop.wait(TICK_S)

    def _drain_commands(self) -> None:
        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                return
            command()

    def _add_live_request(self, request_id: str, src: int, dst: int) -> None:
        self._engine.add_request(Request(request_id, self._engine.now_ms, src, dst))
        # Decisions take 0 s of simulated time (D10): assign now, even while paused, so the
        # decision panel shows the costs immediately.
        self._engine.run_until(self._engine.now_ms)

    def _swap(self, engine: SimulationEngine, allocator: Allocator, scenario: str) -> None:
        self._engine = engine
        self._allocator = allocator
        self._scenario = scenario
        self._metrics = LiveMetrics()
        with self._lock:
            self._used_ids = {p.passenger_id for p in engine.passengers}
            self._next_live = 1
            self._error = None

    def _fail(self, exc: ElevatorError) -> None:
        message = f"simulation stopped: {exc}"
        print(message, file=sys.stderr)
        with self._lock:
            self._error = message
            self._playing = False

    def _call(self, action: Callable[[], T]) -> T:
        """Run ``action`` in the loop thread and wait for its result (or its exception)."""
        future: Future[T] = Future()

        def command() -> None:
            try:
                future.set_result(action())
            except Exception as exc:  # handed over to the waiting HTTP thread, which reports it
                future.set_exception(exc)

        self._commands.put(command)
        try:
            return future.result(timeout=COMMAND_TIMEOUT_S)
        except FutureTimeout as exc:
            raise SimulationError(f"the simulation thread did not answer within {COMMAND_TIMEOUT_S} s") from exc

    def _new_request_id(self) -> str:
        """Next free ``W<n>``; IDs of the requests file are skipped (design 5.8). Caller holds the lock."""
        while f"{LIVE_PREFIX}{self._next_live}" in self._used_ids:
            self._next_live += 1
        return f"{LIVE_PREFIX}{self._next_live}"

    def _esp_fields(self, stats: dict) -> dict:
        """ESP indicator and banner data of design 7.3 (``mode`` ``pc`` when allocating on the PC only)."""
        allocator = self._allocator
        if not isinstance(allocator, EspAllocator):
            return {"mode": "pc", "fallback_reason": None, "waiting_for_esp": False, "esp": None}
        return {
            "mode": allocator.mode,
            "fallback_reason": allocator.fallback_reason,
            "waiting_for_esp": allocator.pending_request_id is not None,
            "esp": {key: stats[key] for key in ("answers", "mismatches", "rtt_ms_mean", "rtt_ms_max")},
        }

    def _publish(self) -> None:
        """Build the snapshot of design 7.3 from the engine (loop thread only) and publish it."""
        engine = self._engine
        snap = engine.snapshot()
        rows = engine.rows
        cars, waiting = cars_and_waiting(snap, engine.config)
        stats = self._allocator.stats()
        with self._lock:
            playing, speed, error = self._playing, self._speed, self._error
        published = {
            "time_s": seconds(snap.now_ms),
            "playing": playing,
            "speed": speed,
            "method": self._allocator.name,
            "scenario": self._scenario,
            **self._esp_fields(stats),
            "building": building_dict(engine.config),
            "cars": cars,
            "waiting": waiting,
            "last_decision": decision_dict(snap.last_decision),
            "metrics": self._metrics.compute(rows),
            "queue_mismatches": stats.get("queue_mismatches", 0),
            "log": [row_dict(r) for r in snap.recent_rows],
            "error": error,
        }
        with self._lock:
            self._snapshot = published
