"""Command-line interface: ``python -m elevator generate | run | compare | serve | fake-esp`` (D32, C7).

Exit codes (design section 3): 0 success, 2 invalid input (every issue printed on stderr, one per
line), 1 internal error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable

from elevator.core.allocators import Allocator, make_allocator
from elevator.core.recording import RecordingAllocator
from elevator.errors import ElevatorError, InvalidInputError
from elevator.experiments.compare import ExperimentRunner, discover_traffic_files
from elevator.files.config_validator import load_config
from elevator.files.message_log import MessageLog
from elevator.files.output_csv import OutputCsvWriter
from elevator.files.requests_csv import RequestsCsvReader, RequestsCsvWriter
from elevator.files.traffic import load_traffic
from elevator.gen.generator import RequestGenerator
from elevator.gui.scenarios import ScenarioCatalog
from elevator.gui.server import GuiServer
from elevator.gui.session import LiveSession
from elevator.sim.engine import RunResult, SimulationEngine

# The web files live next to the package (repository layout of design 3), not in the current folder.
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

EXIT_OK = 0
EXIT_INTERNAL_ERROR = 1
EXIT_INVALID_INPUT = 2

METHODS = ("cost", "round_robin", "nearest")


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser with its five subcommands."""
    parser = argparse.ArgumentParser(
        prog="python -m elevator",
        description="Smart elevator system: request generator, simulator, experiments, GUI, fake ESP.",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="{generate,run,compare,serve,fake-esp}")

    generate = commands.add_parser("generate", help="write a requests.csv from a configuration (D19)")
    generate.add_argument("--config", required=True, help="simulation configuration (contract JSON)")
    generate.add_argument("--traffic", help="optional traffic settings JSON (profile, duration_s, num_requests)")
    generate.add_argument("--seed", type=int, help="replaces the configuration seed")
    generate.add_argument("--out", required=True, help="requests.csv to write")

    run = commands.add_parser("run", help="simulate a requests file and write output.csv")
    run.add_argument("--config", required=True, help="simulation configuration (contract JSON)")
    run.add_argument("--requests", required=True, help="requests.csv to simulate")
    run.add_argument("--method", choices=METHODS, default="cost", help="allocation method (default: cost)")
    run.add_argument("--seed", type=int, help="replaces the configuration seed")
    run.add_argument("--out", default="results/output.csv", help="output.csv to write")
    run.add_argument("--log", help="optional messages.jsonl to record the allocator calls")
    run.add_argument("--esp", metavar="ADDR", help="allocate on the ESP (or fake ESP) at this address")

    compare = commands.add_parser("compare", help="run the experiment grid and compare the methods (D12)")
    compare.add_argument("--config", required=True, help="simulation configuration (contract JSON)")
    compare.add_argument("--traffic-dir", default="configs/traffic", help="folder of <profile>_<load>.json files")
    compare.add_argument("--seeds", type=int, default=20, help="number of seeds per cell, seeds 1..N (default: 20)")
    compare.add_argument("--out", default="results/", help="output folder")

    serve = commands.add_parser("serve", help="start the browser GUI on 127.0.0.1")
    serve.add_argument("--config", required=True, help="simulation configuration (contract JSON)")
    serve.add_argument("--requests", help="optional requests.csv played in the GUI")
    serve.add_argument("--method", choices=METHODS, default="cost", help="allocation method (default: cost)")
    serve.add_argument("--esp", metavar="ADDR", help="allocate on the ESP (or fake ESP) at this address")
    serve.add_argument("--port", type=int, default=8000, help="HTTP port (default: 8000)")

    fake_esp = commands.add_parser("fake-esp", help="serve the ESP HTTP API on the PC with the C++ core (D29)")
    fake_esp.add_argument("--port", type=int, default=8080, help="HTTP port (default: 8080)")
    fake_esp.add_argument("--delay-ms", type=int, default=0, help="delay every reply by this many ms")
    fake_esp.add_argument("--stop-after", type=int, help="stop answering after this many /request")

    return parser


def _generate(args: argparse.Namespace) -> int:
    """``generate``: configuration (+ optional traffic file) -> requests.csv (D19)."""
    config = load_config(Path(args.config))
    if args.seed is not None:
        config = config.with_seed(args.seed)
    traffic = load_traffic(Path(args.traffic) if args.traffic else None)
    requests = RequestGenerator(config, traffic).generate()
    RequestsCsvWriter().write(Path(args.out), requests)
    print(f"wrote {len(requests)} requests ({traffic.profile}, seed {config.seed}) to {args.out}")
    return EXIT_OK


def _run(args: argparse.Namespace) -> int:
    """``run``: configuration + requests.csv -> output.csv and metrics.json (+ optional message log)."""
    if args.esp:
        # The ESP client is task T19; refusing clearly is better than silently running on the PC.
        print("run --esp: not implemented yet (task T19)", file=sys.stderr)
        return EXIT_INVALID_INPUT
    config = load_config(Path(args.config))
    if args.seed is not None:
        config = config.with_seed(args.seed)
    requests = RequestsCsvReader().read(Path(args.requests), config)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    log = None
    if args.log:
        Path(args.log).parent.mkdir(parents=True, exist_ok=True)
        log = MessageLog.open_for_write(Path(args.log))
    try:
        allocator: Allocator = make_allocator(args.method)
        if log is not None:
            allocator = RecordingAllocator(allocator, log, args.method)
        engine = SimulationEngine(config, allocator)
        engine.load_requests(requests)
        result = engine.run_to_completion()
    finally:
        if log is not None:
            log.close()
    OutputCsvWriter().write(out_path, result.rows)
    metrics_path = out_path.parent / "metrics.json"
    _write_metrics(metrics_path, args.method, config.seed, result)
    _print_run_summary(args.method, config.seed, len(requests), out_path, metrics_path, result)
    return EXIT_OK


def _write_metrics(path: Path, method: str, seed: int, result: RunResult) -> None:
    """``metrics.json`` (design 7.4): run metrics, allocator counters and number of state messages."""
    data = {
        "method": method,
        "seed": seed,
        **result.metrics.to_dict(),
        "allocator_stats": result.allocator_stats,
        "state_messages": result.state_messages,
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _print_run_summary(method: str, seed: int, count: int, out_path: Path, metrics_path: Path, result: RunResult) -> None:
    m = result.metrics
    print(f"simulated {count} requests (method {method}, seed {seed}): {len(result.rows)} rows written to {out_path}")
    print(
        f"passengers {m.passengers}, mean total {m.mean_total_s:.3f} s, mean wait {m.mean_wait_s:.3f} s, "
        f"mean ride {m.mean_ride_s:.3f} s, p95 total {m.p95_total_s:.3f} s, max total {m.max_total_s:.3f} s, "
        f"stops {m.stops}, retries {m.retries}"
    )
    print(f"state messages {result.state_messages}, allocator {result.allocator_stats}; metrics written to {metrics_path}")


def _compare(args: argparse.Namespace) -> int:
    """``compare``: D12 grid (methods x traffic files x seeds 1..N) -> compare.csv, summary.json, summary.md."""
    config = load_config(Path(args.config))
    traffic_files = discover_traffic_files(Path(args.traffic_dir))
    # Seeds 1..N: fixed, documented values, so anyone re-running the command gets the same tables.
    seeds = range(1, args.seeds + 1)
    runner = ExperimentRunner(config, traffic_files, seeds, METHODS, progress=print)
    runs = runner.run()
    summary = runner.summarize(runs)
    out_dir = Path(args.out)
    runner.write(out_dir, runs, summary)
    print(f"{len(runs)} runs written to {out_dir / 'compare.csv'}; summary in {out_dir / 'summary.json'} and {out_dir / 'summary.md'}")
    return EXIT_OK


def _serve(args: argparse.Namespace) -> int:
    """``serve``: live simulation in the browser on 127.0.0.1 (design 5.8, 7.3, D27)."""
    if args.esp:
        # The ESP client is task T19; refusing clearly is better than silently running on the PC.
        print("serve --esp: not implemented yet (task T19)", file=sys.stderr)
        return EXIT_INVALID_INPUT
    config = load_config(Path(args.config))
    requests_path = Path(args.requests) if args.requests else None
    # Same default folders as ``compare``: the GUI offers its traffic files and draws its summary.
    catalog = ScenarioCatalog(config, requests_path, Path("configs/traffic"))
    session = LiveSession.from_catalog(catalog, args.method, catalog.default_name(), Path("results/summary.json"))
    try:
        server = GuiServer(session, WEB_DIR, args.port)
    except OSError as exc:
        print(f"cannot listen on 127.0.0.1:{args.port}: {exc}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    host, port = server.address
    session.start()
    # flush: the address must appear at once, also when the output goes to a file or a pipe.
    print(f"GUI running: open http://{host}:{port}/ in a browser (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopping the GUI")
    finally:
        server.shutdown()
        session.stop()
    return EXIT_OK


def _not_implemented(args: argparse.Namespace) -> int:
    """Placeholder for the commands of later tasks (T18)."""
    print(f"{args.command}: not implemented", file=sys.stderr)
    return EXIT_INVALID_INPUT


Handler = Callable[[argparse.Namespace], int]

_HANDLERS: dict[str, Handler] = {
    "generate": _generate,
    "run": _run,
    "compare": _compare,
    "serve": _serve,
    "fake-esp": _not_implemented,
}


def main(argv: list[str] | None = None) -> int:
    """Parse ``argv`` (default: ``sys.argv[1:]``), run the command and return its exit code."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse exits on --help (0) and on usage errors (2); return the code instead so that
        # main() always returns an int, as the interface promises.
        return int(exc.code) if isinstance(exc.code, int) else EXIT_INVALID_INPUT
    try:
        return _HANDLERS[args.command](args)
    except InvalidInputError as exc:
        for line in exc.lines():
            print(line, file=sys.stderr)
        return EXIT_INVALID_INPUT
    except OSError as exc:
        # A missing or unreadable input file is the user's input problem, not a bug.
        print(f"cannot access file: {exc}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    except ElevatorError as exc:
        print(f"internal error: {exc}", file=sys.stderr)
        return EXIT_INTERNAL_ERROR
