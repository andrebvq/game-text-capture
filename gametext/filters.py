"""Cheap, game-agnostic checks run on each capture before it is kept.

Deciding whether a frame actually contains dialogue is left to the extract step
(the vision model), so nothing here is tuned to a particular game's look.
"""
from __future__ import annotations

import numpy as np


def brightness(frame: np.ndarray) -> float:
    return float(frame[::8, ::8].mean())


def is_blank(frame: np.ndarray, threshold: float) -> bool:
    """Black or near-black frame (loading screens, fades)."""
    return brightness(frame) < threshold
