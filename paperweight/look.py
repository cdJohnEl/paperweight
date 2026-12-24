"""Does it still look the same?

Structural similarity on small tiles, at the size a person sees. The *worst* tile
decides, not the average: a missing icon hardly moves an average over a whole page,
but it ruins the tile it was in.

Both pictures are softened very slightly first. Browsers shrink photos of gravel or
grass their own way, and without this step two sharp copies of the same photo differ
in single pixels that nobody can see. ``tests/test_look.py`` holds the edits that must
still be caught, down to a mark a few pixels wide.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image

WINDOW = 8
STRIDE = 4
TILE = 8
C1, C2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2

MIN_TILE = 0.70  # structure in the worst tile
MIN_MEAN = 0.985  # structure over the whole page
MAX_TINT = 9.0  # colour shift of the worst tile, out of 255


@dataclass(frozen=True)
class Look:
    worst: float
    mean: float
    tint: float
    where: tuple[int, int]  # top left corner of the worst tile, in CSS pixels

    @property
    def ok(self) -> bool:
        return self.worst >= MIN_TILE and self.mean >= MIN_MEAN and self.tint <= MAX_TINT


def to_css_pixels(shot: Image.Image, density: int) -> np.ndarray:
    shot = shot.convert("RGB")
    if density > 1:
        shot = shot.reduce(density)
    return np.asarray(shot, dtype=np.float32)


def _box(a: np.ndarray) -> np.ndarray:
    """Mean over WINDOW x WINDOW, sampled every STRIDE pixels."""
    c = np.cumsum(np.cumsum(a, axis=0, dtype=np.float64), axis=1)
    c = np.pad(c, ((1, 0), (1, 0)))
    y = np.arange(0, a.shape[0] - WINDOW + 1, STRIDE)[:, None]
    x = np.arange(0, a.shape[1] - WINDOW + 1, STRIDE)[None, :]
    total = c[y + WINDOW, x + WINDOW] - c[y, x + WINDOW] - c[y + WINDOW, x] + c[y, x]
    return total / WINDOW**2


def _tiles(a: np.ndarray, n: int) -> np.ndarray:
    h, w = a.shape[0] // n * n, a.shape[1] // n * n
    if not h or not w:
        return a.mean(axis=(0, 1), keepdims=True)
    return a[:h, :w].reshape(h // n, n, w // n, n, *a.shape[2:]).mean(axis=(1, 3))


def _soften(a: np.ndarray) -> np.ndarray:
    p = np.pad(a, ((1, 1), (1, 1), (0, 0)), mode="edge")
    p = (p[:-2] + 2 * p[1:-1] + p[2:]) / 4
    return (p[:, :-2] + 2 * p[:, 1:-1] + p[:, 2:]) / 4


def _nudge(a: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """Move half a pixel in either direction, by averaging neighbours."""
    if dy:
        a = (a + np.roll(a, dy, axis=0)) / 2
    if dx:
        a = (a + np.roll(a, dx, axis=1)) / 2
    return a


def _ssim(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    mx, my = _box(x), _box(y)
    vx, vy = _box(x * x) - mx * mx, _box(y * y) - my * my
    cov = _box(x * y) - mx * my
    return ((2 * mx * my + C1) * (2 * cov + C2)) / ((mx * mx + my * my + C1) * (vx + vy + C2))


def compare(a: np.ndarray, b: np.ndarray) -> Look:
    """Compare two RGB arrays of the same size."""
    luma = np.array([0.299, 0.587, 0.114], dtype=np.float32)
    x, y = _soften(a) @ luma, _soften(b) @ luma
    ssim = _ssim(x, y)
    tiles = _tiles(ssim, TILE // STRIDE)
    if tiles.min() < MIN_TILE + 0.1:
        # A photo saved at another size can land half a pixel away. Forgive that much and no more.
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            tiles = np.maximum(tiles, _tiles(_ssim(x, _nudge(y, dy, dx)), TILE // STRIDE))
    row, col = np.unravel_index(int(tiles.argmin()), tiles.shape)
    tint = np.abs(_tiles(a - b, 4 * TILE)).max()
    return Look(float(tiles.min()), float(ssim.mean()), float(tint), (int(col) * TILE, int(row) * TILE))
