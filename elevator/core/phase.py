"""Phases of the algorithm's car model (design 2.5).

Kept in its own module because both ``car_model`` (which owns the phase) and ``timeline`` (which
reads it) need it, and ``car_model`` imports ``timeline``. ``car_model`` re-exports it.
"""

from enum import Enum


class ModelPhase(Enum):
    """What the algorithm believes a car is doing."""

    IDLE = "IDLE"  # doors closed at ``floor``, nothing to do
    OPENING = "OPENING"  # doors opening at ``floor``, fully open at ``t_open_ms``
    AT_FLOOR = "AT_FLOOR"  # doors opened at ``t_open_ms``; exchange ends at ``exchange_end_ms``, then closing
    MOVING = "MOVING"  # left ``floor`` at ``t0_ms`` toward ``target``
