"""Replay a recorded session through the trigger, for offline tuning."""
from __future__ import annotations

import csv
import subprocess
from pathlib import Path
from typing import Iterator

import numpy as np

from .record import read_segment
from .trigger import StabilityTrigger, TriggerParams


def _size(path: Path) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                          "stream=width,height", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout.strip()
    w, h = map(int, out.split(","))
    return w, h


def iter_recording(session_dir: Path) -> Iterator[tuple[float, np.ndarray]]:
    """Yield (t, rgb_frame) for every recorded frame, across segments."""
    rec = Path(session_dir) / "record"
    with (rec / "times.csv").open() as f:
        rows = list(csv.DictReader(f))
    by_seg: dict[int, list[float]] = {}
    for row in rows:
        by_seg.setdefault(int(row["segment"]), []).append(float(row["t"]))
    for seg, times in sorted(by_seg.items()):
        path = rec / f"segment_{seg:03d}.mkv"
        w, h = _size(path)
        for t, frame in zip(times, read_segment(path, w, h)):
            yield t, frame


def replay(session_dir: Path, params: TriggerParams) -> list[dict]:
    """Run the trigger over a recording; frames are already subsampled, so the thumbnail is step=1."""
    trig = StabilityTrigger(params)
    out = []
    for t, frame in iter_recording(session_dir):
        r = trig.update(frame.astype(np.float32).mean(axis=2), t)
        out.append({"t": t, "fire": r.fire, "moving": r.moving, "diff": r.diff,
                    "novel": r.novel_cells, "looping": r.looping_cells})
    return out
