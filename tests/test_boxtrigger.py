"""The experimental dialogue-box trigger on synthetic 320x180 scenes."""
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
