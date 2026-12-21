"""The D12 experiment and the ``compare`` command (design 2.14, 5.6, C8).

Grid: every allocation method x every traffic file (``<profile>_<load>.json``) x every seed. For a given
(traffic file, seed) the requests are generated **once** and the same list is given to every method;
the configuration seed is set to the run seed, so the boarding draws (D20) are the same too. The
comparison is therefore *paired*: the per-seed difference between two methods removes the luck of
the draw, which is why 20 seeds are enough for a useful 95 % interval.

Outputs (design 7.4): ``compare.csv`` (one row per run), ``summary.json`` (means per cell and paired
comparisons; read by the GUI chart through ``/api/results``) and ``summary.md`` (the same tables,
ready to copy into ``docs/results.md``).
"""

from __future__ import annotations

import csv
import json
import math
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from elevator.core.allocators import make_allocator
from elevator.domain.config import BuildingConfig
from elevator.errors import InvalidInputError, ValidationIssue
from elevator.files.traffic import PROFILE_SHARES, TrafficSettings, load_traffic
from elevator.gen.generator import RequestGenerator
from elevator.sim.engine import SimulationEngine
from elevator.sim.metrics import RunMetrics

# The method every baseline is compared with (D3, design 2.14: d_i = baseline - cost).
MAIN_METHOD = "cost"

# Two-sided 95 % Student t values (0.975 quantile) for df = 1..30 (design 2.14). Hard-coded because
# the standard library has no t distribution (D26: nothing to install).
T_975 = (
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
)
# Beyond df = 30 the t distribution is close enough to the normal one (design 2.14).
Z_975 = 1.96

# Metric columns of compare.csv and summary means, in RunMetrics order.
METRIC_KEYS = tuple(RunMetrics.__dataclass_fields__)
CSV_COLUMNS = ("profile", "load", "seed", "method", "requests", *METRIC_KEYS)
# Usual loads first; any other load label comes after them, alphabetically.
LOAD_ORDER = ("light", "heavy")

Progress = Callable[[str], None]


def t_critical(df: int) -> float:
    """Two-sided 95 % critical value of Student's t with ``df`` degrees of freedom."""
    if df < 1:
        raise ValueError(f"degrees of freedom must be >= 1, got {df}")
    return T_975[df - 1] if df <= len(T_975) else Z_975


class PairedComparison:
    """Paired difference of two methods over the same seeds, with its 95 % interval (design 2.14)."""

    @staticmethod
    def compute(baseline: Sequence[float], method: Sequence[float]) -> dict:
        """``d_i = baseline_i - method_i``; returns ``mean_diff_s``, ``std_s`` (sample std),
        ``ci_low_s``, ``ci_high_s`` (``mean ± t(n-1) * s / sqrt(n)``) and ``n``.

        A positive mean means ``method`` is faster than ``baseline``. ``ValueError`` if the lengths
        differ or if there are fewer than 2 pairs (no sample standard deviation then)."""
        if len(baseline) != len(method):
            raise ValueError(f"paired samples must have the same length ({len(baseline)} != {len(method)})")
        n = len(baseline)
        if n < 2:
            raise ValueError(f"a paired comparison needs at least 2 pairs, got {n}")
        diffs = [b - m for b, m in zip(baseline, method)]
        mean = statistics.fmean(diffs)
        std = statistics.stdev(diffs)
        half_width = t_critical(n - 1) * std / math.sqrt(n)
        return {"mean_diff_s": mean, "std_s": std, "ci_low_s": mean - half_width, "ci_high_s": mean + half_width, "n": n}


@dataclass(frozen=True, slots=True)
class TrafficCase:
    """One traffic file of the grid: its profile and load come from the name ``<profile>_<load>.json``."""

    profile: str
    load: str
    settings: TrafficSettings

    def sort_key(self) -> tuple[int, int, str]:
        """D19 profile order, then light before heavy (other labels alphabetically after)."""
        load_rank = LOAD_ORDER.index(self.load) if self.load in LOAD_ORDER else len(LOAD_ORDER)
        return list(PROFILE_SHARES).index(self.profile), load_rank, self.load


def discover_traffic_files(traffic_dir: Path) -> list[Path]:
    """Every ``*.json`` of ``traffic_dir`` (sorted); ``InvalidInputError`` if there is none."""
    if not traffic_dir.is_dir():
        raise InvalidInputError([ValidationIssue(str(traffic_dir), "traffic folder not found")])
    files = sorted(traffic_dir.glob("*.json"))
    if not files:
        raise InvalidInputError([ValidationIssue(str(traffic_dir), "no <profile>_<load>.json traffic file in the folder")])
    return files


def load_traffic_case(path: Path) -> TrafficCase:
    """Read one traffic file and check that its name matches its content (design 5.6)."""
    settings = load_traffic(path)
    # rpartition: profile names themselves contain "_" (up_peak), the load is the last part.
    profile, separator, load = path.stem.rpartition("_")
    issues: list[ValidationIssue] = []
    if not separator or profile not in PROFILE_SHARES or not load:
        issues.append(ValidationIssue(path.name, f"name must be <profile>_<load>.json with profile in {list(PROFILE_SHARES)}"))
    elif profile != settings.profile:
        issues.append(ValidationIssue(path.name, f"file name says profile '{profile}' but the file says '{settings.profile}'"))
    if issues:
        raise InvalidInputError(issues, source=str(path))
    return TrafficCase(profile, load, settings)


class ExperimentRunner:
    """Runs the D12 grid with the local allocators, summarizes it and writes the result files."""

    def __init__(
        self,
        config: BuildingConfig,
        traffic_files: Sequence[Path],
        seeds: Sequence[int],
        methods: Sequence[str],
        progress: Progress | None = None,
    ) -> None:
        """Every input is checked here, before the first run, so a bad file never wastes a long run.

        ``progress`` (optional) receives one line per finished (profile, load) cell."""
        issues: list[ValidationIssue] = []
        if len(seeds) < 2:
            issues.append(ValidationIssue("seeds", f"at least 2 seeds are needed for a paired interval, got {len(seeds)}"))
        if len(set(seeds)) != len(seeds):
            issues.append(ValidationIssue("seeds", "seeds must be distinct"))
        if MAIN_METHOD not in methods:
            issues.append(ValidationIssue("methods", f"the main method '{MAIN_METHOD}' must be part of the comparison"))
        if issues:
            raise InvalidInputError(issues)
        self._config = config
        self._cases = sorted((load_traffic_case(path) for path in traffic_files), key=TrafficCase.sort_key)
        self._check_unique_cells()
        self._seeds = tuple(seeds)
        self._methods = tuple(methods)
        self._progress = progress

    def _check_unique_cells(self) -> None:
        """Two files for the same (profile, load) would silently mix two experiments."""
        seen: set[tuple[str, str]] = set()
        for case in self._cases:
            cell = (case.profile, case.load)
            if cell in seen:
                raise InvalidInputError([ValidationIssue(f"{case.profile}_{case.load}", "two traffic files for the same cell")])
            seen.add(cell)

    # ----- running -----

    def run(self) -> list[dict]:
        """One dict per run: ``profile``, ``load``, ``seed``, ``method``, ``requests``, ``metrics``."""
        runs: list[dict] = []
        for case in self._cases:
            for seed in self._seeds:
                runs.extend(self._run_seed(case, seed))
            if self._progress is not None:
                self._progress(f"{case.profile} {case.load}: {len(self._seeds)} seeds x {len(self._methods)} methods done")
        return runs

    def _run_seed(self, case: TrafficCase, seed: int) -> list[dict]:
        """All methods on the same requests and the same boarding draws (paired design, D20)."""
        config = self._config.with_seed(seed)
        requests = RequestGenerator(config, case.settings).generate()
        runs = []
        for method in self._methods:
            engine = SimulationEngine(config, make_allocator(method))
            engine.load_requests(requests)
            metrics = engine.run_to_completion().metrics
            runs.append(
                {"profile": case.profile, "load": case.load, "seed": seed, "method": method,
                 "requests": len(requests), "metrics": metrics.to_dict()}
            )
        return runs

    # ----- statistics -----

    def summarize(self, runs: Sequence[dict]) -> dict:
        """Means over seeds per (profile, load, method) and paired comparisons ``baseline - cost``."""
        cells: dict[tuple[str, str], list[dict]] = {}
        for run in runs:
            cells.setdefault((run["profile"], run["load"]), []).append(run)
        methods = list(dict.fromkeys(run["method"] for run in runs))
        return {
            "building": self._config.name,
            "main_method": MAIN_METHOD,
            "main_metric": "mean_total_s",
            "confidence": 0.95,
            "methods": methods,
            "seeds": sorted({run["seed"] for run in runs}),
            "cells": [self._summarize_cell(profile, load, cell_runs, methods) for (profile, load), cell_runs in cells.items()],
        }

    def _summarize_cell(self, profile: str, load: str, runs: Sequence[dict], methods: Sequence[str]) -> dict:
        by_method = {method: {run["seed"]: run["metrics"] for run in runs if run["method"] == method} for method in methods}
        means = {
            method: {key: statistics.fmean(metrics[key] for metrics in per_seed.values()) for key in METRIC_KEYS}
            for method, per_seed in by_method.items()
        }
        comparisons = {
            baseline: self._compare(by_method[baseline], by_method[MAIN_METHOD], f"{profile}_{load}")
            for baseline in methods
            if baseline != MAIN_METHOD
        }
        return {"profile": profile, "load": load, "requests": runs[0]["requests"], "means": means, "comparisons": comparisons}

    @staticmethod
    def _compare(baseline: dict[int, dict], main: dict[int, dict], cell: str) -> dict:
        """Pairs the two methods seed by seed on the main metric and adds a plain-language verdict."""
        if baseline.keys() != main.keys():
            raise InvalidInputError([ValidationIssue(cell, "methods were not run on the same seeds; no paired comparison")])
        seeds = sorted(main)
        result = PairedComparison.compute(
            [baseline[seed]["mean_total_s"] for seed in seeds], [main[seed]["mean_total_s"] for seed in seeds]
        )
        # The interval decides: entirely above 0 -> cost faster, entirely below -> the baseline is faster.
        if result["ci_low_s"] > 0:
            verdict = f"{MAIN_METHOD} faster"
        elif result["ci_high_s"] < 0:
            verdict = "baseline faster"
        else:
            verdict = "no significant difference"
        return {**result, "verdict": verdict}

    # ----- files -----

    def write(self, out_dir: Path, runs: Sequence[dict], summary: dict) -> None:
        """Write ``compare.csv``, ``summary.json`` and ``summary.md`` into ``out_dir`` (created if needed)."""
        out_dir.mkdir(parents=True, exist_ok=True)
        self._write_csv(out_dir / "compare.csv", runs)
        (out_dir / "summary.json").write_text(json.dumps(_rounded(summary), indent=2) + "\n", encoding="utf-8")
        (out_dir / "summary.md").write_text(render_markdown(summary), encoding="utf-8")

    @staticmethod
    def _write_csv(path: Path, runs: Sequence[dict]) -> None:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(CSV_COLUMNS)
            for run in runs:
                metrics = run["metrics"]
                writer.writerow(
                    [run["profile"], run["load"], run["seed"], run["method"], run["requests"]]
                    + [_format_value(metrics[key]) for key in METRIC_KEYS]
                )


def _format_value(value: int | float) -> str:
    """Integers as is, times with 3 decimals (millisecond resolution of the simulator)."""
    return str(value) if isinstance(value, int) else f"{value:.3f}"


def _rounded(value: object) -> object:
    """Round every float to 3 decimals so summary.json stays readable (ms resolution)."""
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return value


def render_markdown(summary: dict) -> str:
    """The tables of ``docs/results.md`` sections 2-4, filled from a summary."""
    methods = summary["methods"]
    baselines = [method for method in methods if method != summary["main_method"]]
    seeds = len(summary["seeds"])
    lines = [
        f"# Experiment summary ({summary['building']}, {seeds} seeds per cell)",
        "",
        f"## Mean total time (s), mean over {seeds} seeds",
        "",
        _table_row(["Profile", "Load", "Requests", *methods]),
        _table_row(["---"] * (3 + len(methods))),
    ]
    for cell in summary["cells"]:
        values = [f"{cell['means'][method]['mean_total_s']:.2f}" for method in methods]
        lines.append(_table_row([cell["profile"], cell["load"], str(cell["requests"]), *values]))
    lines += [
        "",
        f"## Paired differences (baseline - {summary['main_method']}, s, 95 % interval)",
        "",
        "A positive difference means the main method is faster; the verdict follows the interval.",
        "",
        _table_row(["Profile", "Load", *(f"{b} - {summary['main_method']}" for b in baselines)]),
        _table_row(["---"] * (2 + len(baselines))),
    ]
    for cell in summary["cells"]:
        lines.append(_table_row([cell["profile"], cell["load"], *(_comparison_text(cell["comparisons"][b]) for b in baselines)]))
    lines += [
        "",
        "## Secondary metrics (mean over seeds)",
        "",
        _table_row(["Profile", "Load", "Method", "Mean wait (s)", "Mean ride (s)", "P95 total (s)", "Max total (s)", "Stops", "Retries",
                    "Max retries per passenger", "Passengers with retries"]),
        _table_row(["---"] * 11),
    ]
    for cell in summary["cells"]:
        for method in methods:
            m = cell["means"][method]
            lines.append(_table_row([
                cell["profile"], cell["load"], method, f"{m['mean_wait_s']:.2f}", f"{m['mean_ride_s']:.2f}",
                f"{m['p95_total_s']:.2f}", f"{m['max_total_s']:.2f}", f"{m['stops']:.1f}", f"{m['retries']:.2f}",
                f"{m['max_retries_per_passenger']:.2f}", f"{m['passengers_with_retries']:.2f}",
            ]))
    return "\n".join(lines) + "\n"


def _comparison_text(comparison: dict) -> str:
    return (
        f"{comparison['mean_diff_s']:+.2f} [{comparison['ci_low_s']:+.2f}, {comparison['ci_high_s']:+.2f}]"
        f" ({comparison['verdict']})"
    )


def _table_row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(cells) + " |"
