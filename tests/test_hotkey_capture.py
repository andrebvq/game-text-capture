"""Hotkey capture with a fake window and fake key presses."""
import json
from dataclasses import replace

import numpy as np

from gametext.config import find_profile, load_profile
from gametext.manual import run_hotkey_capture
from gametext.session import read_session_info
from gametext.window import WindowNotFound

BASE = load_profile(find_profile("triangle_strategy"))
PROFILE = replace(BASE, capture=replace(BASE.capture, sound=None, region=(0.0, 0.0, 1.0, 1.0)))


class Keys:
    """Each wait() returns the next number of presses."""
    def __init__(self, presses):
        self.presses, self.closed = list(presses), False

    def wait(self, timeout):
        return self.presses.pop(0) if self.presses else 1

    def close(self):
        self.closed = True


class Window:
    def __init__(self, frames):
        self.frames, self.matched_title = list(frames), "TRIANGLE STRATEGY  "

    def grab(self):
        f = self.frames.pop(0)
        if isinstance(f, Exception):
            raise f
        return f


def grey(v):
    return np.full((90, 160, 3), v, dtype=np.uint8)


def run(tmp_path, frames, presses):
    keys, out, window = Keys(presses), [], Window(frames)
    session = run_hotkey_capture(PROFILE, tmp_path, "F9", window_factory=lambda t: window,
                                 hotkey_factory=lambda k: keys, max_presses=len(frames),
                                 echo=lambda *a, **k: out.append(" ".join(map(str, a))))
    idx = session / "captures.jsonl"
    saved = [json.loads(l) for l in idx.read_text().splitlines()] if idx.exists() else []
    return session, saved, "\n".join(out), keys


def test_each_press_saves_the_window(tmp_path):
    session, saved, out, keys = run(tmp_path, [grey(100), grey(150), grey(200)], [0, 1, 0, 1, 1])
    assert len(saved) == 3 and {s["kind"] for s in saved} == {"manual"}
    assert all((session / "frames" / s["file"]).exists() for s in saved)
    assert keys.closed
    info = read_session_info(session)
    assert info["mode"] == "hotkey" and info["window"]["size"] == [160, 90]


def test_repeats_and_black_screens_are_skipped(tmp_path):
    session, saved, out, _ = run(tmp_path, [grey(100), grey(100), grey(2), grey(150)], [1, 1, 1, 1])
    assert len(saved) == 2
    assert "Same as the previous capture" in out and "Black screen" in out


def test_missing_window_or_grab_error_does_not_stop_capture(tmp_path):
    frames = [WindowNotFound("No window"), RuntimeError("X error"), grey(120)]
    session, saved, out, _ = run(tmp_path, frames, [1, 1, 1])
    assert len(saved) == 1 and "nothing saved" in out
    assert "X error" in (session / "capture.log").read_text()
