"""Command-line interface: ``python -m elevator generate | run | compare | serve | fake-esp`` (D32, C7).

Exit codes (design section 3): 0 success, 2 invalid input (every issue printed on stderr, one per
line), 1 internal error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable

from elevator.errors import ElevatorError, InvalidInputError
from elevator.files.config_validator import load_config
from elevator.files.requests_csv import RequestsCsvWriter
from elevator.files.traffic import load_traffic
from elevator.gen.generator import RequestGenerator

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
    compare.add_argument("--seeds", type=int, default=20, help="number of seeds per cell (default: 20)")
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


def _not_implemented(args: argparse.Namespace) -> int:
    """Placeholder for the commands of later tasks (T12-T19)."""
    print(f"{args.command}: not implemented", file=sys.stderr)
    return EXIT_INVALID_INPUT


Handler = Callable[[argparse.Namespace], int]

_HANDLERS: dict[str, Handler] = {
    "generate": _generate,
    "run": _not_implemented,
    "compare": _not_implemented,
    "serve": _not_implemented,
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
