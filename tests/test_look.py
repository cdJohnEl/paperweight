import numpy as np
import pytest
from PIL import Image

from paperweight.look import compare


@pytest.fixture(scope="module")
def photo():
    """Fine texture, the hardest case for a comparison that must ignore resampling."""
    rng = np.random.default_rng(3)
    base = np.linspace(60, 190, 320)[None, :, None] * np.ones((320, 1, 3))
    return np.clip(base + rng.normal(0, 14, base.shape), 0, 255).astype(np.float32)


def test_identical(photo):
    look = compare(photo, photo)
    assert look.ok and look.worst == pytest.approx(1)


def test_a_small_mark_is_caught_and_located(photo):
    marked = photo.copy()
    marked[120:130, 200:210] = 255
    look = compare(photo, marked)
    assert not look.ok
    assert abs(look.where[0] - 200) <= 16 and abs(look.where[1] - 120) <= 16


def test_a_missing_word_on_white_is_caught():
    a = np.full((200, 200, 3), 255, np.float32)
    a[90:100, 40:48] = 0
    assert not compare(a, np.full_like(a, 255)).ok


def test_a_colour_shift_is_caught(photo):
    shifted = photo + np.array([0, 0, 24], np.float32)
    assert not compare(photo, shifted).ok


def test_heavy_smoothing_is_caught(photo):
    small = Image.fromarray(photo.astype(np.uint8)).resize((40, 40)).resize((320, 320), Image.BICUBIC)
    assert not compare(photo, np.asarray(small, np.float32)).ok


def test_half_a_pixel_is_forgiven_but_two_pixels_are_not(photo):
    lines = np.full((160, 160, 3), 235, np.float32)
    lines[:, 40:120:9] = 40
    half = (lines + np.roll(lines, 1, axis=1)) / 2
    assert compare(lines, half).worst > compare(lines, np.roll(lines, 2, axis=1)).worst
    assert not compare(lines, np.roll(lines, 2, axis=1)).ok
