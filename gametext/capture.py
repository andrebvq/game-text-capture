"""Capture loop: watch the game window and save a frame each time the screen settles."""
from __future__ import annotations

import csv
import json
import subprocess
import time
from datetime import datetime
from pathlib import Path

from PIL import Image

from .config import GameProfile
from .filters import is_blank
from .record import StreamRecorder
from .trigger import StabilityTrigger, thumbnail
from .window import GameWindow, WindowNotFound, crop_region


def _play(sound: str | None) -> None:
    if sound and Path(sound).exists():
        subprocess.Popen(["paplay", sound], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_capture(profile: GameProfile, out_root: Path, trace: bool = False,
                record: bool = False, quiet: bool = False) -> Path:
    cfg = profile.capture
    session_dir = out_root / profile.name / datetime.now().strftime("%Y%m%d_%H%M%S")
    frames_dir = session_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    trigger = StabilityTrigger(cfg.trigger)
    period = 1.0 / cfg.fps
    index_path = session_dir / "captures.jsonl"
    trace_file = (session_dir / "trace.csv").open("w", newline="") if trace else None
    trace_writer = csv.writer(trace_file) if trace_file else None
    if trace_writer:
        trace_writer.writerow(["t", "diff", "novel_cells", "looping_cells", "moving",
                               "fire", "skipped_same", "grab_ms"])
    recorder = StreamRecorder(session_dir, cfg.fps) if record else None

    window = None
    saved = repeats = blanks = 0
    started = time.monotonic()
    print(f"Session: {session_dir}")
    print(f"Watching '{profile.window_title}'{' (recording)' if record else ''}. Ctrl+C to stop.", flush=True)
    try:
        while True:
            tick_start = time.monotonic()
            try:
                if window is None:
                    window = GameWindow(profile.window_title)
                    print("Game window found.", flush=True)
                t0 = time.monotonic()
                frame = crop_region(window.grab(), cfg.region)
                grab_ms = (time.monotonic() - t0) * 1000
            except WindowNotFound as exc:
                if window is not None or not quiet:
                    print(f"{exc}; retrying...", flush=True)
                window = None
                time.sleep(2.0)
                continue

            now = time.monotonic()
            if recorder:
                recorder.write(frame, now - started)
            result = trigger.update(thumbnail(frame), now)
            if trace_writer:
                trace_writer.writerow([f"{now - started:.3f}", f"{result.diff:.3f}", result.novel_cells,
                                       result.looping_cells, int(result.moving), int(result.fire),
                                       int(result.skipped_same), f"{grab_ms:.1f}"])
            if result.skipped_same:
                repeats += 1
            if result.fire:
                if is_blank(frame, cfg.blank_brightness):
                    blanks += 1
                else:
                    saved += 1
                    stamp = datetime.now()
                    name = f"{stamp.strftime('%Y%m%d_%H%M%S_%f')[:-3]}.{cfg.image_format}"
                    img = Image.fromarray(frame.copy())
                    if cfg.image_format == "jpg":
                        img.save(frames_dir / name, quality=cfg.jpeg_quality)
                    else:
                        img.save(frames_dir / name)
                    with index_path.open("a", encoding="utf-8") as f:
                        f.write(json.dumps({"file": name, "captured_at": stamp.isoformat(timespec="milliseconds"),
                                            "t": round(now - started, 3), "game": profile.name,
                                            "size": list(frame.shape[1::-1])}) + "\n")
                    _play(cfg.sound)
                    if not quiet:
                        print(f"[{saved:4d}] saved {name}", flush=True)

            time.sleep(max(0.0, period - (time.monotonic() - tick_start)))
    except KeyboardInterrupt:
        pass
    finally:
        if trace_file:
            trace_file.close()
        if recorder:
            recorder.close()
    minutes = (time.monotonic() - started) / 60
    print(f"\nStopped after {minutes:.1f} min: {saved} captures, {repeats} repeats skipped, "
          f"{blanks} blank screens skipped.", flush=True)
    return session_dir
