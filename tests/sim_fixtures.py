"""Shared helpers for the simulator tests (T11-T12). Not a test module (no ``test_`` prefix)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from elevator.core.allocators import Allocator, Decision, make_allocator
from elevator.domain.config import BuildingConfig
from elevator.domain.messages import ElevatorState, Request
from elevator.files.traffic import TrafficSettings
from elevator.gen.generator import RequestGenerator
from elevator.sim.engine import RunResult, SimulationEngine
from tests import EXAMPLE_CONFIG, REPO_ROOT

TINY_CONFIG = REPO_ROOT / "configs" / "tiny_capacity.config.json"


def load_raw(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def without_std(raw: dict[str, Any]) -> dict[str, Any]:
    """Same configuration with every boarding ``std`` set to 0 (deterministic boarding, design 2.15)."""
    for elevator in raw["building"]["elevators"]:
        elevator["boarding_time_s"]["std"] = 0.0
    return raw


def config_from(raw: dict[str, Any]) -> BuildingConfig:
    return BuildingConfig.from_wire(raw)


def example_config(std_zero: bool = False) -> BuildingConfig:
    raw = load_raw(EXAMPLE_CONFIG)
    return config_from(without_std(raw) if std_zero else raw)


def tiny_config(std_zero: bool = False) -> BuildingConfig:
    raw = load_raw(TINY_CONFIG)
    return config_from(without_std(raw) if std_zero else raw)


class SpyAllocator(Allocator):
    """Decorator that records every state report and request seen by the allocator (test probe)."""

    def __init__(self, inner: Allocator) -> None:
        self.inner = inner
        self.states: list[ElevatorState] = []
        self.calls: list[str] = []  # "state:E1" / "choose:R1" / "commit:R1:E1", in call order

    @property
    def name(self) -> str:  # type: ignore[override]
        return self.inner.name

    def configure(self, config: BuildingConfig) -> None:
        self.inner.configure(config)

    def on_state(self, state: ElevatorState) -> None:
        self.states.append(state)
        self.calls.append(f"state:{state.elevator_id}")
        self.inner.on_state(state)

    def choose(self, request: Request) -> Decision:
        self.calls.append(f"choose:{request.request_id}")
        return self.inner.choose(request)

    def commit(self, request: Request, elevator_id: str) -> None:
        self.calls.append(f"commit:{request.request_id}:{elevator_id}")
        self.inner.commit(request, elevator_id)

    def stats(self) -> dict:
        return self.inner.stats()


def generated_requests(config: BuildingConfig, profile: str, num_requests: int, duration_s: float) -> list[Request]:
    return RequestGenerator(config, TrafficSettings(profile=profile, duration_s=duration_s, num_requests=num_requests)).generate()


def simulate(config: BuildingConfig, requests: list[Request], method: str) -> tuple[RunResult, SpyAllocator]:
    spy = SpyAllocator(make_allocator(method))
    engine = SimulationEngine(config, spy)
    engine.load_requests(requests)
    return engine.run_to_completion(), spy
