"""Scenarios the GUI can (re)start with: no request, the ``--requests`` file, or a generated traffic.

A scenario only decides which requests are queued at time 0; the passengers typed in the GUI form
come on top of them. Keeping this out of ``LiveSession`` leaves the session with one job (running
the engine) and lets the CLI decide where the files are.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from elevator.core.allocators import Allocator, make_allocator
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import Request
from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.requests_csv import RequestsCsvReader
from elevator.files.traffic import load_traffic
from elevator.gen.generator import RequestGenerator
from elevator.sim.engine import SimulationEngine

EMPTY = "empty"
FILE = "file"


@dataclass(frozen=True, slots=True)
class Scenario:
    """One entry of the GUI's scenario list."""

    name: str  # key sent back by the browser
    label: str  # text shown in the drop-down list


class ScenarioCatalog:
    """Builds a fresh engine for a (method, scenario) pair chosen in the GUI."""

    def __init__(
        self,
        config: BuildingConfig,
        requests_path: Path | None = None,
        traffic_dir: Path | None = None,
        allocator_factory: Callable[[str], Allocator] = make_allocator,
    ) -> None:
        """``allocator_factory`` builds a new allocator from a method name (``ValueError`` if unknown): the
        local ``make_allocator`` by default; the CLI passes an ESP allocator factory for ``serve --esp``."""
        self._config = config
        self._requests_path = requests_path
        self._allocator_factory = allocator_factory
        # Traffic files are optional here: without the folder, the GUI simply offers fewer scenarios.
        self._traffic_files: dict[str, Path] = (
            {path.stem: path for path in sorted(traffic_dir.glob("*.json"))} if traffic_dir and traffic_dir.is_dir() else {}
        )

    @property
    def config(self) -> BuildingConfig:
        return self._config

    def default_name(self) -> str:
        """The file given on the command line if any, else an empty building."""
        return FILE if self._requests_path is not None else EMPTY

    def scenarios(self) -> list[Scenario]:
        """Every scenario the browser may ask for, in display order."""
        items = [Scenario(EMPTY, "Empty building (requests from the form only)")]
        if self._requests_path is not None:
            items.append(Scenario(FILE, f"File: {self._requests_path.name}"))
        items.extend(Scenario(name, f"Generated: {name} (seed {self._config.seed})") for name in self._traffic_files)
        return items

    def requests(self, name: str) -> list[Request]:
        """Requests of a scenario; ``InvalidInputError`` for an unknown name or an invalid file."""
        if name == EMPTY:
            return []
        if name == FILE and self._requests_path is not None:
            return RequestsCsvReader().read(self._requests_path, self._config)
        if name in self._traffic_files:
            # Same generator and seed as ``generate``, so the GUI replays exactly what the CLI would write.
            return RequestGenerator(self._config, load_traffic(self._traffic_files[name])).generate()
        raise InvalidInputError([ValidationIssue("scenario", f"unknown scenario '{name}'")])

    def build(self, method: str, name: str) -> tuple[SimulationEngine, Allocator]:
        """A new allocator and engine with the scenario's requests already queued."""
        requests = self.requests(name)
        try:
            allocator = self._allocator_factory(method)
        except ValueError as exc:
            raise InvalidInputError([ValidationIssue("method", str(exc))]) from exc
        engine = SimulationEngine(self._config, allocator)
        engine.load_requests(requests)
        return engine, allocator
