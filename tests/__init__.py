"""Test suite: ``python3 -m unittest discover -s tests -t .`` from the repository root."""

from pathlib import Path

# Shared locations used by several test modules.
REPO_ROOT = Path(__file__).resolve().parent.parent
CONTRACT_DIR = REPO_ROOT / "docs" / "contract"
EXAMPLE_CONFIG = REPO_ROOT / "configs" / "example.config.json"
