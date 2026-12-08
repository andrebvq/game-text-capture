"""Cheap, game-agnostic checks run on each capture before it is kept.

Deciding whether a frame actually contains dialogue is left to the extract step
(the vision model), so nothing here is tuned to a particular game's look.
"""
from __future__ import annotations

import numpy as np

TEXT_LEVEL = 96          # a pixel this bright on a dark screen is a mark, e.g. a letter
TEXT_FRACTION = 0.0003   # this share of bright pixels is text on black (narration), not a black screen


def brightness(frame: np.ndarray) -> float:
    return float(frame[::8, ::8].mean())


def is_blank(frame: np.ndarray, threshold: float) -> bool:
    """Black or near-black frame (loading screens, fades), unless it shows something bright enough
    to be text: a line of white narration on black is dark on average but must be kept."""
    if frame.size == 0:
        return True
    if brightness(frame) >= threshold:
        return False
    sample = frame[::2, ::2]
    bright = (sample.max(2) if sample.ndim == 3 else sample) >= TEXT_LEVEL
    return bright.mean() < TEXT_FRACTION
