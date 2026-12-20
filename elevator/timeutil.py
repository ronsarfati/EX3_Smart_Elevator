"""Time conversions (D16): integer milliseconds inside the programs, seconds only on the wire.

Rounding once at load time (``floor(x * 1000 + 0.5)``) makes Python and C++ work on the same
integers, so later sums and comparisons can never differ between the two implementations.
"""

import math


def to_ms(x: float) -> int:
    """Round a decimal number of seconds (or any decimal input) to an integer number of thousandths."""
    return math.floor(x * 1000 + 0.5)


def format_ms(ms: int) -> str:
    """Format milliseconds as seconds with exactly 3 decimals (D24), e.g. ``22217 -> "22.217"``.

    Integer arithmetic only, so the text is exact (no float formatting surprises).
    """
    if ms < 0:
        raise ValueError(f"format_ms expects a time >= 0, got {ms}")
    return f"{ms // 1000}.{ms % 1000:03d}"


def seconds(ms: int) -> float:
    """Milliseconds to (float) seconds, for display and wire messages."""
    return ms / 1000
