"""Finish one continuous camera shot from 8-bit display-referred Cycles renders.

The grade assumes Blender has already applied AgX. Bloom, corner softness and
veiling glare approximate lens effects in display space. Two-way optical flow
estimates motion from pixels, so reflections and occlusions can still shimmer.
Run each cut separately and add titles afterwards to keep the flow on the scene.
"""

from functools import lru_cache

import cv2 as cv
import numpy as np


_SHOTS = {f"boston-{i + 1:02d}": i for i in range(10)}
_KNOTS = [0, 10, 25, 48, 76, 104, 145, 173, 205, 236, 255]
_CURVES = [
    [5, 15, 33, 56, 84, 110, 148, 173, 200, 229, 249],
    [3, 11, 28, 51, 81, 110, 151, 177, 207, 235, 251],
    [3, 10, 25, 48, 78, 108, 152, 180, 213, 241, 253],
]
_FILM = np.column_stack([np.interp(np.arange(256), _KNOTS, c) for c in _CURVES])
_FILM = np.round(_FILM).astype(np.uint8).reshape(256, 1, 3)
_MIX = np.array(
    [
        [0.906, 0.073, 0.021],
        [0.014, 0.949, 0.037],
        [0.012, 0.115, 0.873],
    ],
    np.float32,
)


def _byte(image):
    return np.clip(image + 0.5, 0, 255).astype(np.uint8)


def _masks(shot, width, height):
    """The five off-axis sun positions belong only to the Boston cameras."""
    y, x = np.ogrid[-1 : 1 : height * 1j, -1 : 1 : width * 1j]
    radius = (x * 0.90) ** 2 + (y * 0.68) ** 2
    vignette = (1.0 - 0.115 * radius**1.55).astype(np.float32)
    softness = np.clip(0.058 * radius**1.65, 0, 0.16).astype(np.float32)
    lights = {
        0: (0.85, -0.33, 0.029, 1.0),
        1: (0.72, -0.85, 0.088, 0.74),
        4: (-0.51, -1.12, 0.164, 0.67),
        6: (-0.89, -1.07, 0.034, 1.0),
        7: (0.55, -1.01, 0.084, 0.82),
    }
    if shot not in lights:
        return vignette[..., None], 0.0, softness[..., None]
    dx, dy, strength, stretch = lights[shot]
    d2 = ((x - dx) * 1.38) ** 2 + ((y - dy) * stretch) ** 2
    veil = strength * (0.59 * np.exp(-d2 * 1.88) + 0.41 * np.exp(-d2 * 9.5))
    color = [242, 235, 216] if shot == 0 else [175, 219, 255]
    haze = (veil[..., None] * color).astype(np.float32)
    gain = (vignette * (1.0 - veil)).astype(np.float32)
    return gain[..., None], haze, softness[..., None]


def _develop(image, shot, masks):
    height, width = image.shape[:2]
    gain, haze, softness = masks
    color = cv.transform(cv.LUT(image, _FILM), _MIX).astype(np.float32)
    small = cv.resize(color, (max(1, width // 4), max(1, height // 4)), interpolation=cv.INTER_AREA)
    luma = cv.cvtColor(small, cv.COLOR_BGR2GRAY)
    # Ease into highlights to avoid switching bloom on and off as the camera moves.
    gate = np.clip((luma - 169.0) / 80.0, 0, 1)
    bright = gate * gate * (3 - 2 * gate)
    glow = 0.68 * cv.GaussianBlur(bright, (0, 0), 4.9 * width / 1920) + 0.32 * cv.GaussianBlur(
        bright, (0, 0), 17.2 * width / 1920
    )
    bloom = cv.resize(glow, (width, height), interpolation=cv.INTER_LINEAR)
    if shot == 0:
        color = (color - 152.0) * 1.24 + 143.0
    elif shot in (3, 6, 8):
        color = (color - 117.0) * 0.976 + 115.0
        color *= np.array([1.015, 0.998, 0.991], np.float32)
    elif shot == 4:
        color = (color - 101.0) * 1.085 + 109.0
    elif shot == 7:
        color = (color - 107.0) * 1.055 + 110.0
    elif shot == 1:
        color = (color - 117.0) * 1.055 + 119.0
    color += (cv.GaussianBlur(color, (5, 5), 0.91) - color) * softness
    color += bloom[..., None] * np.array([8.0, 11.0, 13.5], np.float32)
    return _byte(color * gain + haze)


def _warp(image, coords, interpolation=cv.INTER_LINEAR):
    return cv.remap(image, coords, None, interpolation, borderMode=cv.BORDER_REPLICATE)


def _motion(read, width, height):
    """Cache adjacent forward and backward fields on at most a 1080p grid."""
    scale = min(1.0, 1920 / width, 1080 / height)
    w, h = max(1, round(width * scale)), max(1, round(height * scale))

    @lru_cache(maxsize=8)
    def field(src, dst):
        first, second = read(src)[1], read(dst)[1]
        if scale < 1:
            first = cv.resize(first, (w, h), interpolation=cv.INTER_AREA)
            second = cv.resize(second, (w, h), interpolation=cv.INTER_AREA)
        if min(w, h) < 48:
            # DIS needs a pyramid of patches larger than very small previews.
            return cv.calcOpticalFlowFarneback(first, second, None, 0.5, 2, 9, 3, 5, 1.2, 0)
        dis = cv.DISOpticalFlow_create(cv.DISOPTICAL_FLOW_PRESET_MEDIUM)
        dis.setFinestScale(1)
        dis.setGradientDescentIterations(19 if scale < 1 else 16)
        dis.setVariationalRefinementIterations(5 if scale < 1 else 4)
        return dis.calc(first, second, None)

    def full_size(src, dst):
        flow = field(src, dst)
        if scale == 1:
            return flow
        flow = cv.resize(flow, (width, height), interpolation=cv.INTER_LINEAR)
        flow *= np.array([width / w, height / h], np.float32)
        return flow

    return full_size


def _stabilized(k, count, read, motion, grid):
    """Accumulate raw neighbors independently, so errors cannot propagate."""
    center, gray = read(k)
    height, width = gray.shape
    ref = gray.astype(np.float32)
    edge = cv.blur(np.abs(ref - cv.GaussianBlur(ref, (7, 7), 1.16)), (5, 5))
    tolerance = 8.0 + np.minimum(18.0, 1.5 * edge)
    total = center.astype(np.float32)
    weights = np.ones_like(ref)
    for step in (-1, 1):
        coords = grid
        live = 1.0
        for distance, strength in ((1, 0.96), (2, 0.70)):
            j = k + distance * step
            if not 0 <= j < count:
                break
            vector = motion(j - step, j)
            if distance == 2:
                vector = _warp(vector, coords)
            coords = coords + vector
            inverse = _warp(motion(j, j - step), coords)
            # Reject occlusions, out-of-frame samples and inconsistent motion.
            dx, dy = cv.split(vector + inverse)
            live = live * np.clip(1.0 - 0.92 * (dx * dx + dy * dy), 0.0, 1.0)
            x, y = coords[..., 0], coords[..., 1]
            live[(x < 0) | (x > width - 1) | (y < 0) | (y > height - 1)] = 0.0
            neighbor = _warp(read(j)[0], coords, cv.INTER_CUBIC)
            err = cv.cvtColor(neighbor, cv.COLOR_BGR2GRAY) - ref
            slow = cv.GaussianBlur(err, (7, 7), 1.16)
            risk = cv.blur(np.abs(err), (5, 5))
            trust = 1.0 / (1.0 + (slow / tolerance) ** 2 + (risk / (tolerance * 1.5)) ** 2)
            trust *= np.clip(1.30 - np.abs(err) / (40.0 + edge * 2.1), 0.0, 1.0)
            weight = live * trust * strength
            total += cv.multiply(neighbor, cv.merge([weight] * 3), dtype=cv.CV_32F)
            weights += weight
    result = cv.divide(total, cv.merge([weights] * 3))
    # Restore a little mid-scale contrast without sharpening individual pixels.
    y = cv.cvtColor(result, cv.COLOR_BGR2GRAY)
    detail = cv.GaussianBlur(y, (5, 5), 0.68) - cv.GaussianBlur(y, (9, 9), 1.35)
    result += np.clip(0.195 * detail, -3.5, 3.5)[..., None]
    return _byte(result)


def frames(paths, look="neutral", stabilize=True):
    """Yield uint8 BGR frames in input order for one equal-size PNG sequence.

    'neutral' skips grading, 'campus' applies a general film curve and
    'boston-01' through 'boston-10' match the original scene-specific grades.
    Set stabilize=False for a single still or a sequence of unrelated proofs.
    Memory use depends on resolution, with a fixed five-frame source cache.
    """
    if look not in ("neutral", "campus") and look not in _SHOTS:
        raise ValueError(f"Unknown look: {look!r}")
    count = len(paths)
    if not count:
        return
    shot = _SHOTS.get(look)
    shape = None
    filtered = stabilize and count > 1

    @lru_cache(maxsize=5 if filtered else 1)
    def read(k):
        image = cv.imread(str(paths[k]), cv.IMREAD_UNCHANGED)
        if image is None:
            raise ValueError(f"Unreadable frame: {paths[k]}")
        if image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] not in (3, 4):
            raise ValueError(f"Expected an 8-bit RGB or RGBA render: {paths[k]}")
        if image.shape[2] == 4:
            image = cv.cvtColor(image, cv.COLOR_BGRA2BGR)
        if shape is not None and image.shape != shape:
            raise ValueError(f"Frame size changed at {paths[k]}: {image.shape} vs {shape}")
        return image, cv.cvtColor(image, cv.COLOR_BGR2GRAY) if filtered else None

    shape = read(0)[0].shape
    height, width = shape[:2]
    masks = _masks(shot, width, height) if look != "neutral" else None
    if filtered:
        grid = np.empty((height, width, 2), np.float32)
        grid[..., 0] = np.arange(width)
        grid[..., 1] = np.arange(height)[:, None]
        motion = _motion(read, width, height)
    for k in range(count):
        if filtered:
            image = _stabilized(k, count, read, motion, grid)
            if shot == 1 and (width, height) == (3840, 2160):
                # Reflections in the right lane of the original UHD street shot.
                lane = image[840:, 2650:].copy()
                low = cv.bilateralFilter(lane, 5, 19, 1.3)
                image[840:, 2650:] = cv.addWeighted(lane, 0.46, low, 0.54, 0.0)
        else:
            image = read(k)[0]
        yield _develop(image, shot, masks) if masks is not None else image
