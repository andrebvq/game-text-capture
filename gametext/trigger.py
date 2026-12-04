"""Decide when to capture: something *new* appeared on screen, then nothing new for a moment.

Games are rarely perfectly still: idle animations, blinking, bobbing "next" arrows,
flickering lights. Those loop, so the screen keeps returning to states seen a moment
ago. A tile only counts as changing when it differs from *every* frame in the last
`history_seconds` ("novel"). A new line of text, a character typing out, or a sprite
walking somewhere new are novel; looping animations are not.

Pure logic with no I/O, so it can be unit-tested with synthetic frames.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np


def thumbnail(frame: np.ndarray, step: int = 4) -> np.ndarray:
    """Cheap grey downscale for change detection (HxWx3 uint8 -> h x w float32)."""
    small = frame[::step, ::step].astype(np.float32)
    return small.mean(axis=2) if small.ndim == 3 else small


def frame_diff(a: np.ndarray, b: np.ndarray) -> float:
    """Mean absolute difference between two thumbnails (0-255). Shape change = max diff."""
    if a.shape != b.shape:
        return 255.0
    return float(np.abs(a - b).mean())


def cell_diffs(a: np.ndarray, b: np.ndarray, grid: tuple[int, int]) -> np.ndarray:
    """Mean absolute difference per tile, shape (rows, cols)."""
    cols, rows = grid
    h, w = a.shape
    ch, cw = h // rows, w // cols
    d = np.abs(a[: ch * rows, : cw * cols] - b[: ch * rows, : cw * cols])
    return d.reshape(rows, ch, cols, cw).mean(axis=(1, 3))


@dataclass(frozen=True)
class TriggerParams:
    stable_seconds: float = 0.35      # nothing new for this long -> capture
    motion_threshold: float = 6.0     # whole-frame change that always counts as motion (scene cuts, fades)
    cell_threshold: float = 5.0       # per-tile difference that counts as a change
    grid: tuple[int, int] = (16, 9)   # tiles (cols, rows)
    history_seconds: float = 3.0      # how far back "seen recently" looks
    noise_window_seconds: float = 6.0  # tiles novel for more than `noise_fraction` of this window are
    noise_fraction: float = 0.15       # background noise (water, rain, particles) and don't block captures...
    strong_threshold: float = 25.0     # ...unless they change by more than this (a bubble appearing over water)
    min_novel_ticks: int = 2          # novelty this many ticks in a row = motion; a single novel tick
                                      # counts only if the change stays (new text) rather than reverting (flicker)
    # --- fixes from the 2026-12 assessment (R1-02, R1-04, R1-09). The defaults keep the earlier
    # behaviour; see README "Tuning" for the replay comparison before switching them on.
    noise_reset_ticks: int = 0        # >0: forget the noise statistics after this many ticks in a row of
                                      # whole-frame motion (a fade, pan or scene change is not "noise")
    fire_on_pending: bool = True      # False: never capture on the first tick of a change; wait one tick
                                      # to see whether it stays (avoids half-drawn transition frames)
    pre_change: bool = False          # True: when a big change starts after a quiet moment, also capture
                                      # the frame just before it (text that was up too briefly to settle)
    pre_change_cells: int = 3         # tiles that must turn novel at once to count as a big change
    pre_change_quiet_ticks: int = 2   # quiet frames needed before a big change for a pre-change capture


@dataclass
class TickResult:
    diff: float            # whole-frame change vs previous frame
    novel_cells: int       # tiles unlike anything in the recent history
    looping_cells: int     # tiles that changed but match a recent frame (animation)
    moving: bool
    fire: bool             # capture this frame
    skipped_same: bool     # would have fired, but matches the previous capture
    fire_prev: float | None = None   # pre-change capture: save the previous tick's frame (its time)


class StabilityTrigger:
    def __init__(self, params: TriggerParams | None = None, **overrides):
        self.p = params or TriggerParams(**overrides)
        self._history: deque[tuple[float, np.ndarray]] = deque()
        self._last_capture: np.ndarray | None = None
        self._last_motion = 0.0
        self._armed = False
        self._novel_streak = 0
        self._novel_log: deque[tuple[float, np.ndarray]] = deque()  # recent per-tile novelty, for noise detection
        self._pending: tuple[np.ndarray, np.ndarray] | None = None  # (tiles, frame before) of a 1-tick change
        self._global_run = 0             # ticks in a row with whole-frame motion (noise reset)
        self._prev_moving = True         # pre-change: was the previous tick moving?
        self._quiet_since: float | None = None
        self._reference_before: np.ndarray | None = None   # _last_capture before the latest capture

    def _push(self, thumb: np.ndarray, now: float) -> None:
        self._history.append((now, thumb))
        while self._history and now - self._history[0][0] > self.p.history_seconds:
            self._history.popleft()

    def discard_capture(self) -> None:
        """The frame of the latest fire (or pre-change capture) was not kept (e.g. a blank screen):
        don't use it as the reference for 'same as the last capture'."""
        self._last_capture = self._reference_before

    def _set_capture(self, thumb: np.ndarray) -> None:
        self._reference_before = self._last_capture
        self._last_capture = thumb

    def update(self, thumb: np.ndarray, now: float) -> TickResult:
        prev_entry = self._history[-1] if self._history else None
        quiet = ([h for t, h in self._history if t >= self._quiet_since]
                 if self.p.pre_change and self._quiet_since is not None else [])
        result = self._update(thumb, now)
        if self.p.pre_change:
            big = result.diff > self.p.motion_threshold or result.novel_cells >= self.p.pre_change_cells
            if (result.moving and big and not self._prev_moving and prev_entry is not None
                    and prev_entry[1].shape == thumb.shape and not result.fire
                    and len(quiet) >= self.p.pre_change_quiet_ticks
                    and self._differs_from_last_capture(prev_entry[1], quiet[:-1])):
                result.fire_prev = prev_entry[0]
                self._set_capture(prev_entry[1])
            if result.moving:
                self._quiet_since = None
            elif self._quiet_since is None:
                self._quiet_since = now
            self._prev_moving = result.moving
        return result

    def _differs_from_last_capture(self, frame: np.ndarray, quiet_frames: list[np.ndarray]) -> bool:
        """`frame` shows something the last capture doesn't, outside tiles that animate while quiet."""
        if self._last_capture is None or self._last_capture.shape != frame.shape:
            return True
        differs = cell_diffs(frame, self._last_capture, self.p.grid) > self.p.cell_threshold
        if not differs.any():
            return False
        spread = np.zeros_like(differs)
        for past in quiet_frames:
            spread |= cell_diffs(frame, past, self.p.grid) > self.p.cell_threshold
        return bool((differs & ~spread).any())

    def _update(self, thumb: np.ndarray, now: float) -> TickResult:
        if not self._history or self._history[-1][1].shape != thumb.shape:
            # First frame (or window resized): treat as a change so this screen can be captured.
            self._history.clear()
            self._novel_log.clear()
            self._push(thumb, now)
            self._last_motion = now
            self._armed = True
            return TickResult(0.0, 0, 0, True, False, False)

        prev = self._history[-1][1]
        diff = frame_diff(thumb, prev)
        vs_prev = cell_diffs(thumb, prev, self.p.grid)
        # Novel = unlike every recent frame (min over history).
        novelty = vs_prev.copy()
        for _, past in list(self._history)[:-1]:
            np.minimum(novelty, cell_diffs(thumb, past, self.p.grid), out=novelty)
        raw_novel = novelty > self.p.cell_threshold
        looping = (vs_prev > self.p.cell_threshold) & ~raw_novel
        # Tiles that are novel most of the time (water, rain, particles) are noise; only strong changes count there.
        logged = raw_novel
        if self.p.noise_reset_ticks:
            # A sustained whole-screen change (fade, pan, new scene) starts over: forget the noise
            # statistics instead of learning the transition itself as noise.
            self._global_run = self._global_run + 1 if diff > self.p.motion_threshold else 0
            if self._global_run >= self.p.noise_reset_ticks:
                self._novel_log.clear()
                logged = np.zeros_like(raw_novel)
        self._novel_log.append((now, logged))
        while now - self._novel_log[0][0] > self.p.noise_window_seconds:
            self._novel_log.popleft()
        noisy = np.mean([m for _, m in self._novel_log], axis=0) > self.p.noise_fraction
        novel = raw_novel & (~noisy | (novelty > self.p.strong_threshold))

        persisted = False
        if novel.any():
            self._novel_streak += 1
            if self._novel_streak == 1:
                self._pending = (novel, prev)
            elif self._novel_streak >= self.p.min_novel_ticks:
                self._pending = None
        else:
            self._novel_streak = 0
            if self._pending is not None:
                # A one-tick change: real if it stayed (new text), noise if it reverted (flicker).
                tiles, before = self._pending
                persisted = bool(((cell_diffs(thumb, before, self.p.grid) > self.p.cell_threshold) & tiles).any())
                self._pending = None
        moving = (diff > self.p.motion_threshold or self._novel_streak >= self.p.min_novel_ticks
                  or persisted)
        self._push(thumb, now)
        result = TickResult(diff, int(novel.sum()), int(looping.sum()), moving, False, False)
        if moving:
            self._last_motion = now
            self._armed = True
            return result
        if not self.p.fire_on_pending and novel.any():
            return result            # a one-tick change is still pending: decide on the next tick

        if self._armed and now - self._last_motion >= self.p.stable_seconds:
            self._armed = False
            if self._last_capture is not None and self._same_as_last_capture(thumb):
                result.skipped_same = True
                return result
            self._set_capture(thumb)
            result.fire = True
        return result

    def _same_as_last_capture(self, thumb: np.ndarray) -> bool:
        """Same screen as the last capture, allowing for tiles that are currently animating."""
        if self._last_capture.shape != thumb.shape:
            return False
        differs = cell_diffs(thumb, self._last_capture, self.p.grid) > self.p.cell_threshold
        if not differs.any():
            return True
        # Tiles that differ only because they animate: they also vary during the current quiet period.
        recent = [h for t, h in self._history if t >= self._last_motion]
        spread = np.zeros_like(differs, dtype=bool)
        for past in recent:
            spread |= cell_diffs(thumb, past, self.p.grid) > self.p.cell_threshold
        return not bool((differs & ~spread).any())
