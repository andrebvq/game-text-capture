"""Triangle Strategy: line events from speech-bubble ink (assessment R1, oracle_tri.py + episodes.py).

Per recorded tick: pixels of the beige speech bubble, and dark "ink" pixels inside it. Ink grows while
a line types, plateaus when it is complete and drops when the bubble clears. Covers speech bubbles
only (not tutorials, menus or the backlog). The completion time can be 1-2 ticks off.
"""
from __future__ import annotations

import numpy as np

from gametext.replay import iter_recording


def _box(m: np.ndarray, k: int = 9) -> np.ndarray:
    c = np.pad(m.astype(np.int32), ((k // 2 + 1, k // 2), (k // 2 + 1, k // 2))).cumsum(0).cumsum(1)
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def ink_trace(session_dir) -> dict[str, np.ndarray]:
    T, BEIGE, INK, REM = [], [], [], []
    prev = None
    for t, f in iter_recording(session_dir):
        R, G, B = (f[..., i].astype(np.int16) for i in range(3))
        beige = ((R >= 165) & (R <= 250) & (G >= 145) & (G <= 235) & (B >= 125) & (B <= 220)
                 & (R - B >= 15) & (R - B <= 75) & (R >= G) & (G >= B))
        ink = (f.astype(np.float32).mean(axis=2) < 120) & (_box(beige) > 0.45)
        T.append(t); BEIGE.append(int(beige.sum())); INK.append(int(ink.sum()))
        REM.append(0 if prev is None else int((prev & ~ink).sum()))
        prev = ink
    return {"t": np.array(T), "beige": np.array(BEIGE), "ink": np.array(INK), "rem": np.array(REM)}


def events_from_trace(z, min_ink: int = 20, min_beige: int = 2000) -> list[dict]:
    t, b, ink, rem = z["t"], z["beige"], z["ink"], z["rem"]
    present = (ink >= min_ink) & (b >= min_beige)
    events, i, n = [], 0, len(t)
    while i < n:
        if not present[i]:
            i += 1
            continue
        s, j = i, i + 1
        while j < n and present[j] and not (rem[j] >= max(20, 0.3 * ink[j - 1])):
            j += 1
        e = j - 1
        if t[e] - t[s] >= 0.3:
            seg = ink[s:e + 1].astype(float)
            sm = np.array([np.median(seg[max(0, q - 1):q + 2]) for q in range(len(seg))])
            grow = np.where(np.diff(np.maximum.accumulate(sm)) >= 4)[0]
            k = int(grow[-1] + 1) if len(grow) else 0
            events.append({"start": float(t[s]), "complete": float(t[s + k]), "end": float(t[e])})
        i = j
    return events


def build(session_dir) -> list[dict]:
    return events_from_trace(ink_trace(session_dir))
