"""The default text-box trigger on synthetic 320x180 scenes."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from gametext.boxtrigger import BoxTrigger

FONT = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
pytestmark = pytest.mark.skipif(not FONT.exists(), reason="needs Noto Sans CJK (fonts-noto-cjk)")
rng = np.random.default_rng(0)
BG = rng.integers(40, 200, (180, 320, 3)).astype(np.uint8)          # busy, textured scene


def scene(text=None, box=(60, 110, 260, 150), bar=None):
    im = Image.fromarray(BG.copy())
    d = ImageDraw.Draw(im)
    if text is not None:
        d.rectangle(box, fill=(225, 210, 190))
        d.text((box[0] + 8, box[1] + 10), text, font=ImageFont.truetype(str(FONT), 12), fill=(40, 30, 30))
    if bar is not None:                                               # a key-guide bar with labels
        d.rectangle((0, 160, 180, 179), fill=(30, 30, 30))
        d.text((10, 163), "人物情報 バックログ 早送り", font=ImageFont.truetype(str(FONT), 10), fill=bar)
    return np.asarray(im)


def run(frames):
    trig = BoxTrigger()
    return [i for i, f in enumerate(frames) if trig.update(f, i * 0.1)["fire"]]


LINE = "ようこそウォルホート家へ。歓迎します。"


def typed(line, **kw):
    return [scene(line[:k], **kw) for k in range(1, len(line) + 1)]


def test_a_typed_line_is_saved_once_after_it_finishes():
    frames = [scene()] * 5 + typed(LINE) + [scene(LINE)] * 30
    fires = run(frames)
    assert len(fires) == 1 and fires[0] >= 5 + len(LINE)


def test_a_pause_while_typing_saves_the_part_then_the_whole():
    half = LINE[:8]
    frames = [scene()] * 5 + typed(half) + [scene(half)] * 15 + typed(LINE)[8:] + [scene(LINE)] * 30
    assert len(run(frames)) == 2              # the fragment (merged later by dedup) and the finished line


def test_no_box_no_capture():
    assert run([scene()] * 40) == []


def test_interface_labels_flipping_are_not_dialogue():
    frames = [scene(bar=(230, 230, 230))] * 30 + [scene(bar=(120, 120, 120))] * 30 + [scene(bar=(230, 230, 230))] * 30
    fires = run(frames)
    assert len(fires) <= 1 and all(f < 30 for f in fires)   # at most once, when the bar first appears


def with_arrow(frame, phase):
    """A blinking 'next' arrow in the box corner, cycling every 10 ticks (as in FFT)."""
    f = frame.copy()
    if phase % 10 < 5:
        f[140:146, 248:254] = (90, 60, 40)
    return f


def test_a_blinking_next_arrow_does_not_stop_the_line_being_saved():
    line2 = "次の台詞です。"
    frames = [scene()] * 5 + typed(LINE) + [scene(LINE)] * 30 + typed(line2) + [scene(line2)] * 30
    frames = [with_arrow(f, i) for i, f in enumerate(frames)]
    assert len(run(frames)) == 2


def two_bubbles(top, bottom):
    im = Image.fromarray(BG.copy())
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(str(FONT), 12)
    for box, text in (((30, 15, 230, 55), top), ((90, 110, 290, 150), bottom)):
        if text is not None:
            d.rectangle(box, fill=(225, 210, 190))
            d.text((box[0] + 8, box[1] + 10), text, font=font, fill=(40, 30, 30))
    return np.asarray(im)


def test_two_bubbles_finishing_a_moment_apart_give_one_save():
    a, b = "上の吹き出しです。", "下の吹き出しはもう少し長い台詞です。"
    frames = [two_bubbles(None, None)] * 5
    frames += [two_bubbles(a[:k], b[:k]) for k in range(1, len(a) + 1)]          # both type together
    frames += [two_bubbles(a, b[:k]) for k in range(len(a) + 1, len(b) + 1)]     # top done first
    frames += [two_bubbles(a, b)] * 30
    assert len(run(frames)) == 1


def test_a_screen_shown_again_is_not_saved_again():
    card, other = scene(LINE), scene("別の台詞です。")
    frames = [scene()] * 5 + [card] * 25 + [scene()] * 10 + [other] * 25 + [scene()] * 10 + [card] * 25
    assert len(run(frames)) == 2              # the card once, the other line once


def test_lines_shown_at_once_in_the_same_box_are_each_saved():
    """Instant text: each new line replaces the last in one tick, with no typing to watch."""
    lines = [LINE, "はい、わかりました。", "それでは参りましょう。"]
    frames = [scene()] * 5 + [f for ln in lines for f in [scene(ln)] * 20]
    assert len(run(frames)) == 3


def test_a_short_reply_typed_in_two_ticks_is_saved():
    frames = [scene()] * 5 + typed(LINE) + [scene(LINE)] * 20 + [scene("は"), scene("はい。")] + [scene("はい。")] * 20
    assert len(run(frames)) == 2


def test_a_label_changing_colour_is_not_new_text():
    lit, dim = scene(bar=(230, 230, 230)), scene(bar=(120, 120, 120))
    frames = [lit] * 30 + ([dim] * 15 + [lit] * 15) * 3
    assert len(run(frames)) <= 1


def test_filtering_only_what_changed_gives_the_same_result_as_filtering_everything():
    from scipy import ndimage as ndi

    from gametext.boxtrigger import _Median
    med, frame = _Median(5), BG.copy()
    for k in range(6):
        if k:
            y, x = rng.integers(0, 170), rng.integers(0, 310)
            frame = frame.copy()
            frame[y:y + 10, x:x + 10] = rng.integers(0, 255, 3)          # a change anywhere, edges too
        assert np.array_equal(med(frame), ndi.median_filter(frame, size=(5, 5, 1)))
