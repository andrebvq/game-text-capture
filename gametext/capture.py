"""Capture loop: watch the game window and save a frame each time the screen settles.

Problems during a session (a failed grab, a full disk, ffmpeg or the sound player dying) are logged
to `<session>/capture.log` and shown on screen, and capture carries on. It stops only when the same
tick keeps failing `max_tick_errors` times in a row. A status line every minute shows that capture
is healthy (frame rate, grab time, captures, blank frames, window size).
"""
from __future__ import annotations

import csv
import json
import shutil
import statistics
import subprocess
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from .config import GameProfile
from .filters import is_blank
from .record import StreamRecorder
from .session import update_session_info, write_session_info
from .trigger import StabilityTrigger, thumbnail
from .window import GameWindow, WindowNotFound, crop_region

TRACE_COLUMNS = ["t", "diff", "novel_cells", "looping_cells", "moving", "fire", "skipped_same", "grab_ms",
                 "fire_prev"]


class _Log:
    """capture.log: timestamped problems, written immediately."""

    def __init__(self, path: Path):
        self._f = path.open("a", encoding="utf-8", buffering=1)

    def __call__(self, msg: str) -> None:
        self._f.write(f"{datetime.now().isoformat(timespec='milliseconds')} {msg}\n")

    def close(self) -> None:
        self._f.close()


class _Sound:
    def __init__(self, path: str | None, warn):
        self.path = path if path and Path(path).exists() else None
        if path and not self.path:
            warn(f"Sound file {path} not found; capture sound off.")
        if self.path and shutil.which("paplay") is None:
            warn("paplay not found (package pulseaudio-utils); capture sound off.")
            self.path = None

    def play(self, warn) -> None:
        if not self.path:
            return
        try:
            subprocess.Popen(["paplay", self.path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            warn(f"Could not play capture sound ({exc}); sound off.")
            self.path = None


class _Status:
    """Counters for the once-a-minute status line."""

    def __init__(self, now: float):
        self.since = now
        self.ticks = 0
        self.grab_ms: list[float] = []
        self.fires = self.saved = self.blanks = self.repeats = 0
        self.max_diff = 0.0

    def line(self, now: float, total_saved: int, size, target_fps: float) -> tuple[str, list[str]]:
        span = max(now - self.since, 1e-9)
        fps = self.ticks / span
        grab = statistics.median(self.grab_ms) if self.grab_ms else float("nan")
        size_s = f"{size[0]}x{size[1]}" if size else "-"
        text = (f"[status] {fps:4.1f} fps, grab {grab:.0f} ms, {self.saved} saved this minute "
                f"({total_saved} total), {self.blanks} blank, {self.repeats} repeats, window {size_s}")
        warnings = []
        if self.ticks and fps < 0.7 * target_fps:
            warnings.append(f"running at {fps:.1f} fps, target {target_fps:g}: the grab or the disk is too slow")
        if self.fires >= 3 and self.blanks / self.fires > 0.5:
            warnings.append(f"{self.blanks} of {self.fires} captures were blank: is the window black or minimised?")
        if self.ticks >= 10 and self.max_diff == 0.0:
            warnings.append("the screen has not changed at all: the game may be frozen or not drawing")
        return text, warnings


def write_frame(frames_dir: Path, index_path: Path, profile: GameProfile, frame: np.ndarray, t: float,
                kind: str) -> str:
    """Save one frame with a unique timestamped name and add it to captures.jsonl."""
    cfg = profile.capture
    stamp = datetime.now()
    name = f"{stamp.strftime('%Y%m%d_%H%M%S_%f')[:-3]}.{cfg.image_format}"
    k = 1
    while (frames_dir / name).exists():                  # two saves in the same millisecond
        name = f"{stamp.strftime('%Y%m%d_%H%M%S_%f')[:-3]}_{k}.{cfg.image_format}"
        k += 1
    img = Image.fromarray(np.ascontiguousarray(frame))
    if cfg.image_format == "jpg":
        img.save(frames_dir / name, quality=cfg.jpeg_quality)
    else:
        img.save(frames_dir / name)
    with index_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"file": name, "captured_at": stamp.isoformat(timespec="milliseconds"),
                            "t": round(t, 3), "game": profile.name, "kind": kind,
                            "size": list(frame.shape[1::-1])}) + "\n")
    return name


def run_capture(profile: GameProfile, out_root: Path, trace: bool = False, record: bool = False,
                quiet: bool = False, profile_path: Path | None = None, *,
                window_factory=GameWindow, recorder_factory=StreamRecorder,
                clock=time.monotonic, sleep=time.sleep, max_ticks: int | None = None,
                max_tick_errors: int = 20, status_every: float = 60.0, echo=print, box: bool = False) -> Path:
    cfg = profile.capture
    session_dir = out_root / profile.name / datetime.now().strftime("%Y%m%d_%H%M%S")
    frames_dir = session_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    write_session_info(session_dir, profile, profile_path, trace=trace, record=record, window=None,
                       trigger="box" if box else "stability")
    log = _Log(session_dir / "capture.log")

    def warn(msg: str) -> None:
        log(f"WARNING {msg}")
        echo(f"Warning: {msg}", flush=True)

    if box:
        from .boxtrigger import LiveBoxTrigger
        trigger = LiveBoxTrigger(cfg.box)
    else:
        trigger = StabilityTrigger(cfg.trigger)
    period = 1.0 / cfg.fps
    index_path = session_dir / "captures.jsonl"
    trace_file = (session_dir / "trace.csv").open("w", newline="", buffering=1) if trace else None
    trace_writer = csv.writer(trace_file) if trace_file else None
    if trace_writer:
        trace_writer.writerow(TRACE_COLUMNS)
    recorder = recorder_factory(session_dir, cfg.fps) if record else None
    sound = _Sound(cfg.sound, warn)

    window = None
    size = None
    prev = None                     # (t, full-resolution frame) of the previous tick, for pre-change captures
    saved = repeats = blanks = 0
    errors_in_a_row = 0
    last_error = None
    ticks = 0
    started = clock()
    status = _Status(started)
    echo(f"Session: {session_dir}")
    echo(f"Watching '{profile.window_title}'{' (recording)' if record else ''}. Ctrl+C to stop.", flush=True)

    def save(frame: np.ndarray, t: float, kind: str = "settled") -> None:
        nonlocal saved
        name = write_frame(frames_dir, index_path, profile, frame, t, kind)
        saved += 1
        status.saved += 1
        sound.play(warn)
        if not quiet:
            echo(f"[{saved:4d}] saved {name}", flush=True)

    try:
        while max_ticks is None or ticks < max_ticks:
            ticks += 1
            tick_start = clock()
            try:
                try:
                    if window is None:
                        window = window_factory(profile.window_title)
                        echo(f"Game window found: '{getattr(window, 'matched_title', profile.window_title)}'",
                             flush=True)
                    t0 = clock()
                    frame = crop_region(window.grab(), cfg.region)
                    grab_ms = (clock() - t0) * 1000
                except WindowNotFound as exc:
                    if window is not None or not quiet:
                        echo(f"{exc}; retrying...", flush=True)
                    log(f"window lost or not found: {exc}")
                    window = None
                    prev = None
                    sleep(2.0)
                    continue

                now = clock()
                if size != frame.shape[1::-1]:
                    if size is not None:
                        warn(f"window size changed from {size[0]}x{size[1]} to "
                             f"{frame.shape[1]}x{frame.shape[0]}")
                    size = frame.shape[1::-1]
                    update_session_info(session_dir, window={
                        "title": getattr(window, "matched_title", profile.window_title), "size": list(size)})
                if recorder:
                    try:
                        recorder.write(frame, now - started)
                    except Exception as exc:          # ffmpeg died, disk full, ...
                        warn(f"recording stopped ({type(exc).__name__}: {exc}); capture continues")
                        log(traceback.format_exc())
                        try:
                            recorder.close()
                        except Exception:
                            pass
                        recorder = None
                        update_session_info(session_dir, record_stopped_at=round(now - started, 3))

                result = trigger.update_frame(frame, now) if box else trigger.update(thumbnail(frame), now)
                status.ticks += 1
                status.grab_ms.append(grab_ms)
                status.max_diff = max(status.max_diff, result.diff)
                if trace_writer:
                    trace_writer.writerow([f"{now - started:.3f}", f"{result.diff:.3f}", result.novel_cells,
                                           result.looping_cells, int(result.moving), int(result.fire),
                                           int(result.skipped_same), f"{grab_ms:.1f}",
                                           int(result.fire_prev is not None)])
                if result.skipped_same:
                    repeats += 1
                    status.repeats += 1
                # Pre-change capture: the frame just before a big change began (text that was up
                # too briefly to settle). The trigger names the previous tick; we kept its frame.
                if result.fire_prev is not None and prev is not None:
                    status.fires += 1
                    if is_blank(prev[1], cfg.blank_brightness):
                        trigger.discard_capture()
                        blanks += 1
                        status.blanks += 1
                    else:
                        save(prev[1], prev[0], kind="pre_change")
                if result.fire:
                    status.fires += 1
                    if is_blank(frame, cfg.blank_brightness):
                        trigger.discard_capture()     # don't compare later captures with a black frame
                        blanks += 1
                        status.blanks += 1
                    else:
                        save(frame, now - started)
                prev = (now - started, frame)          # each grab is a new buffer: no copy needed
                errors_in_a_row = 0
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as exc:
                errors_in_a_row += 1
                log(f"ERROR on tick {ticks} ({errors_in_a_row} in a row):\n{traceback.format_exc()}")
                desc = f"{type(exc).__name__}: {exc}"
                if desc != last_error:
                    echo(f"Error: {desc} (details in capture.log); capture continues", flush=True)
                    last_error = desc
                if errors_in_a_row >= max_tick_errors:
                    echo(f"Stopping: {errors_in_a_row} errors in a row. See {session_dir / 'capture.log'}",
                         flush=True)
                    break
                window = None if not isinstance(exc, OSError) else window   # X errors: reconnect
                sleep(min(1.0, 0.1 * errors_in_a_row))
                continue

            now = clock()
            if now - status.since >= status_every:
                text, warnings = status.line(now, saved, size, cfg.fps)
                echo(text, flush=True)
                for w in warnings:
                    warn(w)
                status = _Status(now)
            sleep(max(0.0, period - (clock() - tick_start)))
    except KeyboardInterrupt:
        pass
    finally:
        if trace_file:
            trace_file.close()
        if recorder:
            try:
                recorder.close()
            except Exception as exc:
                log(f"recorder close failed: {exc}")
        log.close()
    minutes = (clock() - started) / 60
    echo(f"\nStopped after {minutes:.1f} min: {saved} captures, {repeats} repeats skipped, "
         f"{blanks} blank screens skipped.", flush=True)
    return session_dir
