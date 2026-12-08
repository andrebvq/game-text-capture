"""Replay a recorded session through the trigger, for offline tuning.

A recording (`capture --record`) stores every tick at the trigger's own resolution, so a replay
feeds the trigger exactly the input the live run had. Whether it also makes the same decisions
depends on the settings and code: by default a replay uses the settings stored in the session's
session.json and warns when the code has changed since the session was captured.
"""
from __future__ import annotations

import csv
import subprocess
import sys
from pathlib import Path
from typing import Iterator

import numpy as np

from .record import STEP, read_segment
from .session import code_version, read_session_info, session_profile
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


def recorded_params(session_dir: Path, warn=None) -> TriggerParams:
    """The trigger settings the session was captured with (defaults for sessions without session.json)."""
    warn = warn or (lambda m: print(f"Warning: {m}", file=sys.stderr))
    info = read_session_info(session_dir)
    if not info:
        warn(f"{session_dir} has no session.json: replaying with the current default settings, "
             "which may not be what captured it")
        return TriggerParams()
    now = code_version()
    then = info.get("code", {})
    if then.get("commit") and now.get("commit") and then["commit"] != now["commit"]:
        warn(f"session captured with commit {then['commit'][:8]}, replaying with {now['commit'][:8]}: "
             "decisions may differ from the live run")
    return session_profile(session_dir).capture.trigger


def recorded_box_params(session_dir: Path):
    """The text-box settings the session was captured with (sessions from before they were
    recorded in session.json: the current defaults)."""
    from .boxtrigger import BoxParams
    if not read_session_info(session_dir):
        return BoxParams()
    return session_profile(session_dir).capture.box


def replay_many(session_dir: Path, configs: dict[str, TriggerParams], blank_brightness: float | None = None,
                ticks: bool = False) -> dict[str, dict]:
    """Run several triggers over one decoding pass of a recording.

    Returns name -> {"fires": [t, ...] (every capture, including pre-change ones, at the time of the
    frame captured), "pre_change": [t, ...], "blank": [t, ...], "n_ticks", "duration"}.
    With `blank_brightness`, frames below it are treated like the live loop does (not kept, so not the
    trigger's reference); without it every fire counts as kept, as in HEAD's replay.
    """
    trigs = {k: StabilityTrigger(p) for k, p in configs.items()}
    out = {k: {"fires": [], "pre_change": [], "blank": [], "ticks": []} for k in configs}
    n, t_last, prev = 0, 0.0, None
    for t, frame in iter_recording(session_dir):
        thumb = frame.astype(np.float32).mean(axis=2)      # already subsampled: thumbnail with step 1
        dark = blank_brightness is not None and brightness_of_recorded(frame) < blank_brightness
        for k, trig in trigs.items():
            r = trig.update(thumb, t)
            o = out[k]
            if r.fire_prev is not None and prev is not None:
                prev_t, prev_dark = prev
                if prev_dark:
                    trig.discard_capture()
                    o["blank"].append(prev_t)
                else:
                    o["fires"].append(prev_t)
                    o["pre_change"].append(prev_t)
            if r.fire:
                if dark:
                    trig.discard_capture()
                    o["blank"].append(t)
                else:
                    o["fires"].append(t)
            if ticks:
                o["ticks"].append((t, r.diff, r.novel_cells, r.looping_cells, r.moving, r.fire))
        prev = (t, dark)
        n += 1
        t_last = t
    for o in out.values():
        o["fires"].sort()
        o["n_ticks"] = n
        o["duration"] = t_last
    return out


def brightness_of_recorded(frame: np.ndarray) -> float:
    """The live blank check samples every 8th pixel of the full frame; a recording keeps every
    STEP-th pixel, so the same samples are every (8 // STEP)-th recorded pixel."""
    k = max(1, 8 // STEP)
    return float(frame[::k, ::k].mean())


def recorded_trigger(session_dir: Path) -> str:
    """'box' or 'stability': the trigger a session was captured with (older sessions: stability)."""
    return (read_session_info(session_dir) or {}).get("trigger", "stability")


def replay_box(session_dir: Path, params=None) -> dict:
    """Run the box trigger over a recording. Returns {"fires": [t, ...], "n_ticks", "duration"}.
    The recording keeps every STEP-th pixel of the frame; the trigger resizes it to its own width
    (320 px) as the live loop does, so it sees nearly the same picture."""
    from .boxtrigger import BoxTrigger
    trig = BoxTrigger(params)
    fires, n, t_last = [], 0, 0.0
    for t, frame in iter_recording(session_dir):
        if trig.update(frame, t)["fire"]:
            fires.append(t)
        n, t_last = n + 1, t
    return {"fires": fires, "n_ticks": n, "duration": t_last}


def replay(session_dir: Path, params: TriggerParams | None = None) -> list[dict]:
    """Per-tick results of one trigger over a recording (settings default to the session's own)."""
    params = params or recorded_params(session_dir)
    res = replay_many(session_dir, {"x": params}, ticks=True)["x"]
    return [{"t": t, "diff": d, "novel": nv, "looping": lp, "moving": mv, "fire": f}
            for t, d, nv, lp, mv, f in res["ticks"]]
