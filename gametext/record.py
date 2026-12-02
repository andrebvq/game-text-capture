"""Lossless low-res recording of the capture stream, for replaying and tuning the trigger offline.

Frames are stored at the same subsampling the trigger uses (every `step`-th pixel), so
replaying them reproduces the live trigger input exactly.
"""
from __future__ import annotations

import csv
import shutil
import subprocess
from pathlib import Path

import numpy as np

STEP = 4


class StreamRecorder:
    def __init__(self, session_dir: Path, fps: float):
        if shutil.which("ffmpeg") is None:
            raise RuntimeError("--record needs ffmpeg on PATH")
        self.dir = session_dir / "record"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.fps = fps
        self._proc: subprocess.Popen | None = None
        self._shape: tuple[int, int] | None = None
        self._segment = 0
        self._times = (self.dir / "times.csv").open("w", newline="")
        self._writer = csv.writer(self._times)
        self._writer.writerow(["segment", "frame", "t"])
        self._frame = 0

    def _open(self, h: int, w: int) -> None:
        self.close_segment()
        self._segment += 1
        self._frame = 0
        self._shape = (h, w)
        path = self.dir / f"segment_{self._segment:03d}.mkv"
        self._proc = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
             "-s", f"{w}x{h}", "-r", str(self.fps), "-i", "-",
             "-c:v", "libx264rgb", "-qp", "0", "-preset", "ultrafast", str(path)],
            stdin=subprocess.PIPE,
        )

    def write(self, frame: np.ndarray, t: float) -> None:
        small = np.ascontiguousarray(frame[::STEP, ::STEP])
        h, w = small.shape[:2]
        if self._shape != (h, w):
            self._open(h, w)   # new segment when the window size changes
        self._proc.stdin.write(small.tobytes())
        self._writer.writerow([self._segment, self._frame, f"{t:.3f}"])
        self._frame += 1

    def close_segment(self) -> None:
        if self._proc is not None:
            self._proc.stdin.close()
            self._proc.wait()
            self._proc = None

    def close(self) -> None:
        self.close_segment()
        self._times.close()


def read_segment(path: Path, w: int, h: int):
    """Yield RGB frames (h x w x 3) from a recorded segment."""
    proc = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        stdout=subprocess.PIPE,
    )
    size = w * h * 3
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3)
    finally:
        proc.stdout.close()
        proc.wait()
