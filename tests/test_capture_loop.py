"""The capture loop with a fake window, recorder and clock: errors don't end a session."""
import json
from dataclasses import replace

import numpy as np

from gametext import capture as capture_mod
from gametext.capture import run_capture
from gametext.config import find_profile, load_profile
from gametext.session import read_session_info, session_profile
from gametext.window import WindowNotFound

BASE = load_profile(find_profile("triangle_strategy"))
PROFILE = replace(BASE, capture=replace(BASE.capture, sound=None, region=(0.0, 0.0, 1.0, 1.0)))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += max(s, 0.0)


def screens(n, change_every=20):
    """A screen that changes to a new flat grey every `change_every` ticks (one capture each)."""
    return [np.full((90, 160, 3), 40 + 30 * ((i // change_every) % 6), dtype=np.uint8) for i in range(n)]


class FakeWindow:
    def __init__(self, frames, fail_on=(), clock=None):
        self.frames, self.fail_on, self.i, self.clock = frames, set(fail_on), 0, clock
        self.matched_title = "TRIANGLE STRATEGY  "

    def grab(self):
        i = self.i
        self.i += 1
        if i in self.fail_on:
            raise RuntimeError(f"grab failed on {i}")
        return self.frames[min(i, len(self.frames) - 1)]


def run(tmp_path, window, n, **kw):
    clock = Clock()
    out = []
    kw.setdefault("profile", PROFILE)
    session = run_capture(kw.pop("profile"), tmp_path, window_factory=lambda title: window, clock=clock,
                          sleep=clock.sleep, max_ticks=n, echo=lambda *a, **k: out.append(" ".join(map(str, a))),
                          **kw)
    saved = [json.loads(l) for l in (session / "captures.jsonl").read_text().splitlines()] \
        if (session / "captures.jsonl").exists() else []
    return session, saved, "\n".join(out)


def test_errors_on_some_ticks_do_not_end_the_session(tmp_path):
    session, saved, out = run(tmp_path, FakeWindow(screens(100), fail_on={5, 30, 31}), 100)
    assert len(saved) >= 4                                     # kept capturing after the errors
    log = (session / "capture.log").read_text()
    assert log.count("ERROR on tick") == 3 and "grab failed on 30" in log
    assert "capture continues" in out


def test_persistent_errors_stop_after_n_in_a_row(tmp_path):
    session, saved, out = run(tmp_path, FakeWindow(screens(50), fail_on=set(range(10, 50))), 50,
                              max_tick_errors=5)
    assert "Stopping: 5 errors in a row" in out


def test_recorder_failure_turns_recording_off_and_capture_continues(tmp_path):
    class DyingRecorder:
        def __init__(self, session_dir, fps):
            self.n = 0

        def write(self, frame, t):
            self.n += 1
            if self.n == 3:
                raise BrokenPipeError("ffmpeg exited")

        def close(self):
            pass

    session, saved, out = run(tmp_path, FakeWindow(screens(80)), 80, record=True, recorder_factory=DyingRecorder)
    assert len(saved) >= 3
    assert "recording stopped" in out
    assert read_session_info(session)["record_stopped_at"] > 0


def test_missing_paplay_turns_sound_off(tmp_path, monkeypatch):
    sound = tmp_path / "beep.oga"
    sound.write_bytes(b"x")
    monkeypatch.setattr(capture_mod.shutil, "which", lambda name: None)
    profile = replace(PROFILE, capture=replace(PROFILE.capture, sound=str(sound)))
    session, saved, out = run(tmp_path / "s", FakeWindow(screens(60)), 60, profile=profile)
    assert len(saved) >= 2 and "paplay not found" in out


def test_lost_window_is_retried(tmp_path):
    class Flaky(FakeWindow):
        def grab(self):
            if self.i == 7:
                self.i += 1
                raise WindowNotFound("Window lost")
            return super().grab()

    session, saved, out = run(tmp_path, Flaky(screens(60)), 60)
    assert "Window lost; retrying" in out and len(saved) >= 2


def test_status_line_and_frozen_screen_warning(tmp_path):
    frozen = [np.full((90, 160, 3), 90, dtype=np.uint8)] * 40
    session, saved, out = run(tmp_path, FakeWindow(frozen), 40, status_every=2.0)
    assert "[status]" in out and "window 160x90" in out
    assert "has not changed at all" in out


def test_box_trigger_health_check_sees_a_moving_screen_as_alive(tmp_path):
    """The default trigger reports how much the screen changed, not how many boxes it found: a
    minute of play with no text box on screen is not a frozen game."""
    rng = np.random.default_rng(1)
    moving = [rng.integers(0, 255, (90, 160, 3), dtype=np.uint8) for _ in range(40)]
    session, saved, out = run(tmp_path, FakeWindow(moving), 40, status_every=2.0, box=True)
    assert "[status]" in out and "has not changed at all" not in out
    session, saved, out = run(tmp_path / "b", FakeWindow([moving[0]] * 40), 40, status_every=2.0, box=True)
    assert "has not changed at all" in out


def test_box_settings_come_from_the_profile_and_are_recorded(tmp_path):
    toml = tmp_path / "g.toml"
    toml.write_text('name = "g"\nwindow_title = "G"\n[capture.box]\nstill_time = 0.6\n')
    profile = replace(load_profile(toml), capture=replace(load_profile(toml).capture, sound=None))
    assert profile.capture.box.still_time == 0.6
    session, saved, out = run(tmp_path, FakeWindow(screens(30)), 30, profile=profile, box=True)
    assert session_profile(session).capture.box.still_time == 0.6       # replay gets it back


def test_session_json_records_settings_and_window(tmp_path):
    session, saved, out = run(tmp_path, FakeWindow(screens(30)), 30, trace=True)
    info = read_session_info(session)
    assert info["game"] == "triangle_strategy"
    assert info["profile"]["capture"]["trigger"]["noise_fraction"] == PROFILE.capture.trigger.noise_fraction
    assert info["window"] == {"title": "TRIANGLE STRATEGY  ", "size": [160, 90]}
    assert "commit" in info["code"]
    assert session_profile(session) == PROFILE              # extract/replay get the exact settings back


def test_extract_finds_the_profile_without_relying_on_the_folder_name(tmp_path):
    session, saved, out = run(tmp_path, FakeWindow(screens(30)), 30)
    moved = tmp_path / "anywhere" / "my_session"
    moved.parent.mkdir()
    session.rename(moved)
    assert session_profile(moved).name == "triangle_strategy"


def test_trace_rows_are_on_disk_while_capturing(tmp_path):
    seen = {}

    class Peek(FakeWindow):
        def grab(self):
            if self.i == 20:
                seen["rows"] = len(next(tmp_path.glob("*/*/trace.csv")).read_text().splitlines())
            return super().grab()

    run(tmp_path, Peek(screens(30)), 30, trace=True)
    assert seen["rows"] >= 15                                 # not held back in a buffer


def test_pre_change_frame_is_saved_from_the_live_loop(tmp_path):
    """With pre_change on, a line held too briefly to settle is saved from the previous tick's
    full-resolution frame, and marked as such in captures.jsonl."""
    base = np.full((90, 160, 3), 100, dtype=np.uint8)
    lines = []
    for k in range(3):
        f = base.copy()
        f[50:85, 10:150] = 20 + 60 * k                  # a dialogue box with different content
        lines.append(f)
    frames = [base] * 10
    for f in lines:
        frames += [f] * 4 + [base] * 6                   # shown 0.4 s: too short to settle
    trig = replace(PROFILE.capture.trigger, pre_change=True, noise_reset_ticks=3, fire_on_pending=False)
    profile = replace(PROFILE, capture=replace(PROFILE.capture, trigger=trig))
    session, saved, out = run(tmp_path, FakeWindow(frames), len(frames), profile=profile, trace=True)
    pre = [s for s in saved if s["kind"] == "pre_change"]
    assert len(pre) == 3
    from PIL import Image
    values = sorted(int(np.asarray(Image.open(session / "frames" / s["file"]))[70, 80, 0]) for s in pre)
    assert [abs(v - e) <= 3 for v, e in zip(values, (20, 80, 140))] == [True] * 3   # JPEG: about right
    assert "fire_prev" in (session / "trace.csv").read_text().splitlines()[0]
