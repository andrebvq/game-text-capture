"""The black-screen check run on every capture."""
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from gametext.filters import is_blank

FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"


def test_black_and_dark_fades_are_blank():
    assert is_blank(np.zeros((1080, 1920, 3), np.uint8), 8.0)
    assert is_blank(np.full((1080, 1920, 3), 5, np.uint8), 8.0)


def test_a_normal_scene_is_not_blank():
    assert not is_blank(np.full((1080, 1920, 3), 90, np.uint8), 8.0)


def test_a_line_of_narration_on_black_is_not_blank():
    im = Image.new("RGB", (1920, 1080))
    try:
        font = ImageFont.truetype(FONT, 40)
    except OSError:
        font = ImageFont.load_default(size=40)
    ImageDraw.Draw(im).text((700, 520), "そして、夜が明けた。", font=font, fill=(235, 235, 235))
    frame = np.asarray(im)
    assert frame[::8, ::8].mean() < 8.0          # dark on average: the old check threw it away
    assert not is_blank(frame, 8.0)


def test_an_empty_frame_is_blank():
    assert is_blank(np.zeros((0, 0, 3), np.uint8), 8.0)
