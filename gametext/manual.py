"""Capture on demand: save the game window each time you press a hotkey.

No trigger guesses when text has finished: you press the key when a line or the game's backlog is on
screen. Presses that save the same picture as the previous capture, or a black screen, are skipped.
"""
from __future__ import annotations

import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np

from .capture import _Log, _Sound, write_frame
from .config import GameProfile
from .filters import is_blank
from .hotkey import Hotkey
from .session import update_session_info, write_session_info
from .window import GameWindow, WindowNotFound, crop_region

SAME = 1.0     # mean absolute pixel difference below which a capture repeats the previous one


def run_hotkey_capture(profile: GameProfile, out_root: Path, key: str = "F9", profile_path: Path | None = None,
                       *, window_factory=GameWindow, hotkey_factory=Hotkey, clock=time.monotonic,
                       max_presses: int | None = None, echo=print) -> Path:
    cfg = profile.capture
    hotkey = hotkey_factory(key)                       # fail before creating a session folder
    session_dir = out_root / profile.name / datetime.now().strftime("%Y%m%d_%H%M%S")
    frames_dir = session_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    write_session_info(session_dir, profile, profile_path, mode="hotkey", hotkey=key, window=None)
    log = _Log(session_dir / "capture.log")

    def warn(msg: str) -> None:
        log(f"WARNING {msg}")
        echo(f"Warning: {msg}", flush=True)

    sound = _Sound(cfg.sound, warn)
    index_path = session_dir / "captures.jsonl"
    started = clock()
    window, last, size = None, None, None
    saved = skipped = presses = 0
    echo(f"Session: {session_dir}")
    echo(f"Press {key} to capture the '{profile.window_title}' window. Ctrl+C to stop.", flush=True)
    try:
        while max_presses is None or presses < max_presses:
            n = hotkey.wait(0.5)
            if not n:
                continue
            presses += n
            try:
                if window is None:
                    window = window_factory(profile.window_title)
                    echo(f"Game window found: '{getattr(window, 'matched_title', profile.window_title)}'",
                         flush=True)
                frame = crop_region(window.grab(), cfg.region)
            except WindowNotFound as exc:
                window = None
                echo(f"{exc}: nothing saved.", flush=True)
                log(f"window not found: {exc}")
                continue
            except Exception as exc:
                window = None
                echo(f"Error: {type(exc).__name__}: {exc}: nothing saved (details in capture.log)", flush=True)
                log(traceback.format_exc())
                continue
            if size != frame.shape[1::-1]:
                size = frame.shape[1::-1]
                update_session_info(session_dir, window={
                    "title": getattr(window, "matched_title", profile.window_title), "size": list(size)})
            if is_blank(frame, cfg.blank_brightness):
                skipped += 1
                echo("Black screen: not saved.", flush=True)
                continue
            if last is not None and last.shape == frame.shape and \
                    np.abs(last.astype(np.int16) - frame).mean() < SAME:
                skipped += 1
                echo("Same as the previous capture: not saved.", flush=True)
                continue
            try:
                name = write_frame(frames_dir, index_path, profile, frame, clock() - started, "manual")
            except OSError as exc:
                echo(f"Error saving: {exc}", flush=True)
                log(traceback.format_exc())
                continue
            last = frame
            saved += 1
            sound.play(warn)
            echo(f"[{saved:4d}] saved {name}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        hotkey.close()
        log.close()
    echo(f"\nStopped after {(clock() - started) / 60:.1f} min: {saved} captures, {skipped} presses skipped.",
         flush=True)
    return session_dir
