"""The three trigger fixes (assessment R1-02, R1-04, R1-09) on synthetic 1080p scenes with real
Japanese glyphs. Each scene fails with the earlier behaviour (the defaults) and passes with its fix.

The current tests in test_trigger.py paint whole tiles, which is why the typing defect went unnoticed;
these render text the way a game does.
"""
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from gametext.filters import is_blank
from gametext.trigger import StabilityTrigger, TriggerParams, thumbnail

FONT = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
pytestmark = pytest.mark.skipif(not FONT.exists(), reason="needs Noto Sans CJK (fonts-noto-cjk)")

W, H = 1920, 1080
LINES = ["それでは、また明日会いましょう。", "今日はいい天気ですね、散歩に行こう。",
         "ノーゼリアの未来のために戦うのだ。", "港に向かいましょう、皆が待っている。"]
FIXED = dict(noise_reset_ticks=3, fire_on_pending=False, pre_change=True)


@lru_cache(maxsize=None)
def background() -> np.ndarray:
    rng = np.random.default_rng(0)
    bg = (rng.integers(60, 120, (H // 8, W // 8, 1)) * np.ones((1, 1, 3))).astype(np.uint8)
    return np.asarray(Image.fromarray(bg).resize((W, H), Image.BILINEAR))


@lru_cache(maxsize=None)
def screen(line: str | None, box: bool = True) -> np.ndarray:
    """Thumbnail of the scene with a dialogue box showing `line` (None = empty box)."""
    im = Image.fromarray(background().copy())
    d = ImageDraw.Draw(im)
    if box:
        d.rectangle([160, 800, 1760, 1020], fill=(30, 30, 40))
    if line:
        d.text((200, 830), line, font=ImageFont.truetype(str(FONT), 32), fill=(255, 255, 255))
    return thumbnail(np.asarray(im))


def run(seq, **params):
    trig = StabilityTrigger(TriggerParams(**params))
    return [trig.update(th.astype(np.float32), i * 0.1) for i, th in enumerate(seq)]


def captured(results, spans):
    """Which [start, end) tick spans got a capture (a fire, or a pre-change capture of a frame inside)."""
    times = [i for i, r in enumerate(results) if r.fire]
    times += [round(r.fire_prev / 0.1) for r in results if r.fire_prev is not None]
    return [any(a <= t < b for t in times) for a, b in spans]


def test_fixed_settings_change_nothing_unless_switched_on():
    assert TriggerParams().noise_reset_ticks == 0 and TriggerParams().fire_on_pending
    assert not TriggerParams().pre_change


def test_noise_reset_keeps_in_place_line_changes_after_a_fade():
    """R1-04: a fade from black makes every tile look 'noisy' for seconds, hiding the next in-place
    line changes. Scene: 1 s black, 0.5 s fade-in to line 1, then lines 2-4 swapped in place every 2 s."""
    black = np.zeros_like(screen(LINES[0]))
    seq = [black] * 10 + [screen(LINES[0]) * ((k + 1) / 5) for k in range(5)]
    spans = []
    for line in LINES:
        spans.append((len(seq), len(seq) + 20))
        seq += [screen(line)] * 20
    assert not all(captured(run(seq), spans))                       # earlier behaviour loses a line
    assert all(captured(run(seq, noise_reset_ticks=3), spans))
    assert all(captured(run(seq, **FIXED), spans))


def test_pre_change_captures_lines_held_too_briefly_to_settle():
    """R1-02: auto-advance or a fast reader. Each line is fully shown for 0.4 s, then its bubble
    closes for 0.6 s. A capture needs 0.35 s of stillness after the change settles, so none fire in time."""
    seq, spans = [screen(None, box=False)] * 10, []
    for line in LINES:
        spans.append((len(seq), len(seq) + 4))
        seq += [screen(line)] * 4 + [screen(None, box=False)] * 6
    assert captured(run(seq), spans) == [False] * 4
    results = run(seq, **FIXED)
    assert all(captured(results, spans))
    assert all(r.fire_prev is None or not r.fire for r in results)  # never two captures in one tick


def test_no_capture_on_the_first_tick_of_a_change():
    """R1-09: a line settles, then something else starts changing exactly when the stability time has
    passed (here a portrait fading in, half drawn on its first tick). The earlier behaviour captures
    that half-drawn frame. NoPend waits a tick; the next tick shows the change is still going, and the
    capture comes once the portrait has settled."""
    line = screen(LINES[0])
    half, full = line.copy(), line.copy()
    half[20:80, 380:460] = line[20:80, 380:460] * 0.5 + 220 * 0.5
    full[20:80, 380:460] = 220
    seq = [screen(None, box=False)] * 10 + [line] * 5 + [half] + [full] * 10
    transition = 15
    assert run(seq)[transition].fire                               # earlier behaviour: captures it
    nopend = run(seq, fire_on_pending=False)
    assert not nopend[transition].fire
    assert any(r.fire for r in nopend[transition + 1:])           # the settled frame is captured


def test_blank_frame_is_not_kept_as_the_reference():
    """Verifier 5.3: a capture thrown away as blank used to become the 'last capture', so the same
    line before and after a black-out was saved twice."""
    black = np.zeros((H, W, 3), dtype=np.uint8)
    line = np.asarray(Image.fromarray(background().copy()))
    frames = [line] * 10 + [black] * 10 + [line] * 10

    def kept(discard: bool) -> int:
        trig, n = StabilityTrigger(TriggerParams()), 0
        for i, f in enumerate(frames):
            r = trig.update(thumbnail(f), i * 0.1)
            if r.fire:
                if is_blank(f, 8.0):
                    if discard:
                        trig.discard_capture()
                else:
                    n += 1
        return n

    assert kept(discard=False) == 2                                # the duplicate
    assert kept(discard=True) == 1
