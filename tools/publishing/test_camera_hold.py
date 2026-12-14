"""Drift-only camera hold: straight-line drift is removed, hand shake remains."""
from __future__ import annotations

import math
import unittest

import numpy as np

from tools.publishing import camera_hold as ch
from tools.publishing.restart_shift import translation

SIZE = 128
FRAMES = 20
DRIFT = (0.75, 0.4)
SHAKE = 1.4


def texture(seed: int, size: int) -> np.ndarray:
    noise = np.random.default_rng(seed).random((size, size))
    spectrum = np.fft.fft2(noise)
    fy = np.fft.fftfreq(size)[:, None]
    fx = np.fft.fftfreq(size)[None, :]
    smooth = np.fft.ifft2(spectrum * np.exp(-(fx ** 2 + fy ** 2) * 80)).real
    smooth = (smooth - smooth.min()) / (smooth.max() - smooth.min())
    return (smooth * 200 + 20).astype(np.float64)


def pack_yuv(gray: np.ndarray) -> np.ndarray:
    h, w = gray.shape
    chroma = np.full((h // 2, w // 2), 128, np.uint8)
    y = np.clip(np.round(gray), 0, 255).astype(np.uint8)
    return np.concatenate([y.ravel(), chroma.ravel(), chroma.ravel()])


def luma(frame: np.ndarray, width: int, height: int) -> np.ndarray:
    return frame[: width * height].reshape(height, width).astype(np.float32)


def path_against_first(frames: np.ndarray, width: int, height: int) -> list[tuple[float, float]]:
    layers = [luma(f, width, height) for f in frames]
    first = layers[0]
    return [translation(first, layer) for layer in layers]


def consecutive_lengths(path: list[tuple[float, float]]) -> list[float]:
    out = []
    for (x0, y0), (x1, y1) in zip(path, path[1:]):
        out.append(math.hypot(x1 - x0, y1 - y0))
    return out


class DriftOnlyHoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        canvas = texture(17, SIZE * 4)
        margin = SIZE
        shake = np.random.default_rng(29).uniform(-SHAKE, SHAKE, (FRAMES + 1, 2))
        spans = []
        for k in range(FRAMES + 1):
            ox = margin + k * DRIFT[0] + shake[k, 0]
            oy = margin + k * DRIFT[1] + shake[k, 1]
            ox_i, oy_i = int(round(ox)), int(round(oy))
            spans.append(pack_yuv(canvas[oy_i:oy_i + SIZE, ox_i:ox_i + SIZE]))
        cls.raw = np.stack(spans[:FRAMES])
        cls.after = spans[FRAMES]
        cls.width = cls.height = SIZE

    def test_drift_is_removed_but_shake_stays(self):
        before = path_against_first(self.raw, self.width, self.height)
        corrected, out_w, out_h, record = ch.hold(self.raw, self.width, self.height, after=self.after)
        self.assertTrue(record['detrend'])
        self.assertLess(out_w, self.width)
        after_path = path_against_first(corrected, out_w, out_h)
        self.assertGreater(math.hypot(*before[-1]), 8.0)
        self.assertLess(math.hypot(*after_path[-1]), 3.0)
        raw_steps = consecutive_lengths(before)
        held_steps = consecutive_lengths(after_path)
        self.assertGreater(np.std(raw_steps), 0.2)
        self.assertGreater(np.std(held_steps), 0.2)
        self.assertGreater(np.std(held_steps), 0.35 * np.std(raw_steps))

    def test_full_lock_pins_every_frame_to_the_first(self):
        corrected, out_w, out_h, record = ch.hold(self.raw, self.width, self.height)
        self.assertFalse(record['detrend'])
        path = path_against_first(corrected, out_w, out_h)
        for dx, dy in path:
            self.assertLess(math.hypot(dx, dy), 0.6)


if __name__ == '__main__':
    unittest.main()