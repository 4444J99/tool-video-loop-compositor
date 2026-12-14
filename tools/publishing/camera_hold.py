"""Hold a hand-held span steady: full lock, or drift-only using homography (numpy only).

Season 2's ``lock_h.py`` registers each frame to the first with a perspective warp, exposure
gain and offset. Passing the frame after the span removes only the straight-line drift toward
that frame and keeps the camera's own small movement. Translation-only ``--detrend`` in the
older ``forward.py`` beside it does not match that behaviour.

    from tools.publishing.camera_hold import hold

    corrected, width, height, record = hold(frames, width, height, after=next_frame)

``frames`` are yuv420p buffers (Y full size, U and V quarter size) like FFmpeg's raw output.
Returns cropped frames, the new width and height, and a JSON-serialisable record of the warp.
"""
from __future__ import annotations

import math

import numpy as np

from tools.publishing.restart_shift import translation

METHOD = 'tools.publishing.camera_hold homography with exposure gain and offset'


def sample(plane: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    h, w = plane.shape
    x, y = np.clip(x, 0, w - 1), np.clip(y, 0, h - 1)
    x0, y0 = np.minimum(x.astype(int), w - 2), np.minimum(y.astype(int), h - 2)
    fx, fy = x - x0, y - y0
    return ((plane[y0, x0] * (1 - fx) + plane[y0, x0 + 1] * fx) * (1 - fy)
            + (plane[y0 + 1, x0] * (1 - fx) + plane[y0 + 1, x0 + 1] * fx) * fy)


def warp(p: np.ndarray, x: np.ndarray, y: np.ndarray, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    s, cx, cy = width / 2, width / 2, height / 2
    u, v = (x - cx) / s, (y - cy) / s
    d = p[6] * u + p[7] * v + 1
    a = ((1 + p[0]) * u + p[1] * v + p[2]) / d
    b = (p[3] * u + (1 + p[4]) * v + p[5]) / d
    return a * s + cx, b * s + cy


def fit(first: np.ndarray, frame: np.ndarray, width: int, height: int) -> tuple[np.ndarray, float, float]:
    s = width / 2
    dx, dy = translation(first, frame)
    p = np.array([0, 0, dx / s, 0, 0, dy / s, 0, 0], float)
    gain, bias = 1.0, 0.0
    ys, xs = np.mgrid[3:height - 3:2, 3:width - 3:2].astype(float)
    xs, ys = xs.ravel(), ys.ravel()
    target = first[ys.astype(int), xs.astype(int)]
    gy_full, gx_full = np.gradient(frame)
    u, v = (xs - width / 2) / s, (ys - height / 2) / s
    for _ in range(40):
        a, b = warp(p, xs, ys, width, height)
        value = sample(frame, a, b)
        gx, gy = gain * sample(gx_full, a, b) * s, gain * sample(gy_full, a, b) * s
        d = p[6] * u + p[7] * v + 1
        an, bn = (a - width / 2) / s, (b - height / 2) / s
        jacobian = np.stack([gx * u / d, gx * v / d, gx / d, gy * u / d, gy * v / d, gy / d,
                             -(gx * an + gy * bn) * u / d, -(gx * an + gy * bn) * v / d,
                             value, np.ones_like(value)], axis=1)
        residual = gain * value + bias - target
        scale = max(1.4826 * float(np.median(np.abs(residual))), 1.0)
        weight = np.minimum(1.0, 1.345 * scale / np.maximum(np.abs(residual), 1e-9))
        matrix = jacobian.T @ (jacobian * weight[:, None])
        step = np.linalg.solve(matrix + 1e-6 * np.diag(np.diag(matrix)) + 1e-9 * np.eye(10),
                               -jacobian.T @ (weight * residual))
        p += step[:8]
        gain += step[8]
        bias += step[9]
        if np.abs(step[:8]).max() * s < 0.005:
            break
    return p, gain, bias


def matrix(p: np.ndarray) -> np.ndarray:
    """The 3x3 homography of warp parameters ``p`` in normalised coordinates."""
    return np.array([[1 + p[0], p[1], p[2]], [p[3], 1 + p[4], p[5]], [p[6], p[7], 1.0]])


def parameters(m: np.ndarray) -> np.ndarray:
    """Warp parameters of homography ``m`` (inverse of ``matrix``)."""
    m = m / m[2, 2]
    return np.array([m[0, 0] - 1, m[0, 1], m[0, 2], m[1, 0], m[1, 1] - 1, m[1, 2], m[2, 0], m[2, 1]])


def hold(frames: np.ndarray, width: int, height: int, after: np.ndarray | None = None):
    """Register each frame; with ``after``, remove only drift toward that following frame."""
    def plane(f: np.ndarray) -> np.ndarray:
        return f[:width * height].reshape(height, width).astype(np.float64)

    if after is None:
        first = plane(frames[0])
        fits = [(np.zeros(8), 1.0, 0.0)] + [fit(first, plane(f), width, height) for f in frames[1:]]
    else:
        end, gain_end, bias_end = fit(plane(frames[0]), plane(after), width, height)
        n = len(frames)
        # Homographies compose multiplicatively: centre the interpolated drift on its midpoint
        # transform instead of subtracting parameters, which only works for pure translation.
        middle = np.linalg.inv(matrix(0.5 * end))
        fits = [(parameters(matrix(k / n * end) @ middle), 1 + k / n * (gain_end - 1), k / n * bias_end)
                for k in range(n)]
    ys, xs = np.mgrid[0:height, 0:width].astype(float)
    largest_x = largest_y = 0.0
    for p, _, _ in fits:
        a, b = warp(p, xs, ys, width, height)
        largest_x = max(largest_x, float(np.abs(a - xs).max()))
        largest_y = max(largest_y, float(np.abs(b - ys).max()))
    largest = max(largest_x, largest_y)
    margin_x = 2 * math.ceil((largest_x + 2) / 2)
    margin_y = 2 * math.ceil((largest_y + 2) / 2)
    w2, h2 = width - 2 * margin_x, height - 2 * margin_y
    if w2 <= 0 or h2 <= 0:
        raise ValueError(f'camera movement of {largest:.1f} px leaves no common area in a {width}x{height} frame')
    # Pixel centres are integer indices, the convention ``fit`` uses; chroma index c sits at luma 2c.
    ly, lx = np.mgrid[margin_y:height - margin_y, margin_x:width - margin_x].astype(float)
    cy, cx = np.mgrid[margin_y // 2:height // 2 - margin_y // 2,
                      margin_x // 2:width // 2 - margin_x // 2].astype(float)
    out = []
    for f, (p, gain, bias) in zip(frames, fits):
        y = plane(f)
        u = f[width * height:width * height * 5 // 4].reshape(height // 2, width // 2).astype(np.float64)
        v = f[width * height * 5 // 4:].reshape(height // 2, width // 2).astype(np.float64)
        y = gain * sample(y, *warp(p, lx, ly, width, height)) + bias
        a, b = warp(p, cx * 2, cy * 2, width, height)
        u, v = sample(u, a / 2, b / 2), sample(v, a / 2, b / 2)
        out.append(np.concatenate([np.clip(np.round(q), 0, 255).astype(np.uint8).ravel() for q in (y, u, v)]))
    record = dict(method=METHOD, margin=max(margin_x, margin_y), margin_x=margin_x, margin_y=margin_y,
                  largest_shift=round(largest, 2), detrend=after is not None,
                  gain=[round(float(g), 4) for _, g, _ in fits],
                  offset=[round(float(o), 2) for _, _, o in fits],
                  warp=[[round(float(q), 6) for q in p] for p, _, _ in fits])
    return np.stack(out), w2, h2, record
