"""Entry point of ``python -m elevator``: delegates to the CLI and exits with its code."""

from elevator.cli import main

raise SystemExit(main())
