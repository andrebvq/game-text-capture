import numpy as np

from gametext.config import find_profile, load_profile
from gametext.trigger import StabilityTrigger, TriggerParams, cell_diffs, frame_diff, thumbnail

H, W = 90, 160  # 16x9 grid -> 10x10 px tiles


def frame(value: float = 100.0) -> np.ndarray:
    return np.full((H, W), float(value), dtype=np.float32)


def with_patch(base: np.ndarray, r: int, c: int, value: float) -> np.ndarray:
    f = base.copy()
    f[r * 10:(r + 1) * 10, c * 10:(c + 1) * 10] = value
    return f


def run(trigger, frames, dt=0.1):
    return [trigger.update(f, i * dt) for i, f in enumerate(frames)]


def make(**kw):
    kw.setdefault("stable_seconds", 0.3)
    return StabilityTrigger(TriggerParams(**kw))


def test_fires_once_after_change_then_still():
    seq = [frame(0)] + [frame(50)] * 11
    assert sum(r.fire for r in run(make(), seq)) == 1


def test_continuous_motion_never_fires():
    seq = [frame(i * 10 % 250) for i in range(30)]
    assert not any(r.fire for r in run(make(), seq))


def test_text_typing_out_delays_capture_until_line_complete():
    # One "character" tile appears per tick: tiny whole-frame change, novel tile each time.
    box = frame(100)
    seq = [box] * 5
    current = box
    for k in range(10):
        current = with_patch(current, 4, 2 + k, 20)
        seq.append(current)
    seq += [current] * 6
    results = run(make(), seq)
    assert all(r.diff < 6.0 for r in results[5:15])
    assert not any(results[i].fire for i in range(6, 15))
    assert any(r.fire for r in results[15:])


def test_looping_animation_does_not_block_capture():
    # A "bobbing arrow" alternating between two states forever: seen before, so not motion.
    base = frame(100)
    seq = [with_patch(base, 7, 12, 60 if i % 2 else 140) for i in range(40)]
    results = run(make(), seq)
    assert any(r.fire for r in results)
    assert results[-1].novel_cells == 0 and results[-1].looping_cells == 1


def test_lone_flicker_is_ignored():
    base = frame(100)
    seq = [base] * 6 + [with_patch(base, 2, 2, 30)] + [base] * 6
    results = run(make(), seq)
    assert sum(r.fire for r in results) == 1  # only the opening screen


def test_returning_to_same_screen_is_skipped():
    seq = [frame(0)] * 6 + [frame(100)] * 2 + [frame(0)] * 6
    results = run(make(), seq)
    assert sum(r.fire for r in results) == 1
    assert sum(r.skipped_same for r in results) == 1


def test_new_line_in_same_bubble_is_not_skipped():
    a = frame(100)
    b = with_patch(with_patch(a, 4, 3, 20), 4, 4, 20)
    seq = [a] * 6 + [b] * 6
    assert sum(r.fire for r in run(make(), seq)) == 2


def test_helpers():
    rgb = np.zeros((8, 8, 3), dtype=np.uint8)
    t = thumbnail(rgb, step=4)
    assert t.shape == (2, 2)
    assert frame_diff(t, t) == 0.0
    assert frame_diff(t, np.zeros((3, 3), dtype=np.float32)) == 255.0
    assert cell_diffs(frame(0), frame(10), (16, 9)).shape == (9, 16)


def test_shinchan_profile_loads():
    p = load_profile(find_profile("shinchan"))
    assert p.window_title == "Shin chan Shiro and the Coal Town"
    assert p.capture.trigger.grid == (16, 9)
    assert p.capture.trigger == TriggerParams(**{**p.capture.trigger.__dict__})


def test_noisy_background_does_not_block_capture():
    """Water/rain: a region that never stops changing must not keep the screen 'moving' forever."""
    rng = np.random.default_rng(0)
    trig = StabilityTrigger(TriggerParams())
    base = np.full((90, 160), 100.0, dtype=np.float32)
    fires = []
    for i in range(120):                      # 12 s at 10 fps
        f = base.copy()
        f[60:90, :] = 100 + rng.uniform(-15, 15, (30, 160))   # bottom third: constant noise
        if i >= 70:
            f[10:20, 40:120] = 230            # a dialogue bubble appears at 7 s and stays
        if trig.update(f, i / 10).fire:
            fires.append(i / 10)
    assert any(7.0 <= t <= 8.5 for t in fires), fires
