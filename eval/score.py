"""Score capture times against line events, always next to a timer with the same number of captures.

A line event is one line of text on screen: when it appeared (`start`), when it finished typing
(`complete`) and when it went away (`end`). A trigger is good if it captures each line once it is
complete, with few captures overall. Counting "a capture somewhere near the line" is not enough: a
fixed-interval timer passes that test at any rate (assessment R1-03). So every score here is shown
next to the score of a timer that captures exactly as many frames; a trigger change is only worth
having if it beats that timer.
"""
from __future__ import annotations

import numpy as np


def score(events: list[dict], fires, stable: float = 0.35) -> dict:
    """events: dicts with start, complete, end (seconds). fires: capture times."""
    fires = np.sort(np.asarray(fires, dtype=float))
    out = dict(lines=len(events), complete=0, partial_fires=0, complete_fires=0, never=0, partial_only=0,
               too_short=0, captures=len(fires), latencies=[])
    for e in events:
        inside = fires[(fires >= e["start"]) & (fires <= e["end"] + 0.05)]
        part = inside[inside < e["complete"]]
        comp = inside[inside >= e["complete"]]
        out["partial_fires"] += len(part)
        out["complete_fires"] += len(comp)
        if len(comp):
            out["complete"] += 1
            out["latencies"].append(float(comp[0] - e["complete"]))
        elif e["end"] - e["complete"] < stable + 0.1:
            out["too_short"] += 1          # finished text stayed up too briefly for a stability rule
        elif len(part):
            out["partial_only"] += 1
        else:
            out["never"] += 1
    lat = np.array(out["latencies"]) if out["latencies"] else np.array([np.nan])
    out["latency_median"] = float(np.median(lat))
    out["latency_p90"] = float(np.percentile(lat, 90))
    return out


def timer_fires(n: int, duration: float, phase: float) -> np.ndarray:
    step = duration / max(n, 1)
    return np.arange(phase * step, duration, step)


def timer_baseline(events: list[dict], n: int, duration: float, phases: int = 6) -> float:
    """Mean complete-line count of a fixed-interval timer with n captures, over several start offsets."""
    return float(np.mean([score(events, timer_fires(n, duration, k / phases))["complete"]
                          for k in range(phases)]))


def interval_hits(intervals: list[tuple[float, float]], fires, before: float = 3.0, after: float = 1.0) -> int:
    """Coarse labels (a line is on screen somewhere in [a, b]): hits with any capture in [a-before, b+after].
    Only meaningful next to the same-count timer, which saturates at high capture rates."""
    fires = np.asarray(fires, dtype=float)
    return sum(1 for a, b in intervals if ((fires >= a - before) & (fires <= b + after)).any())


def interval_timer(intervals, n: int, duration: float, phases: int = 6, **kw) -> float:
    return float(np.mean([interval_hits(intervals, timer_fires(n, duration, k / phases), **kw)
                          for k in range(phases)]))
