# -*- coding: utf-8 -*-
"""基础图像工具：缩放、连通域、SDF 抗锯齿、alpha 合成。"""

from collections import deque

import numpy as np
from PIL import Image


def resize_rgb(img: np.ndarray, size: int) -> np.ndarray:
    """RGB float HxWx3 -> 指定方形尺寸，Lanczos 重采样。"""
    im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")
    im = im.resize((size, size), Image.LANCZOS)
    return np.asarray(im).astype(np.float32)


def resize_rgba_premultiplied(rgba: np.ndarray, w: int, h: int,
                              resample=Image.LANCZOS) -> np.ndarray:
    """预乘 alpha 的 RGBA 缩放，避免透明边缘出现白/黑描边。"""
    arr = np.asarray(rgba, dtype=np.float32)
    a = arr[..., 3:4] / 255.0
    pm = np.concatenate([arr[..., :3] * a, arr[..., 3:4]], axis=2)
    im = Image.fromarray(np.clip(pm, 0, 255).astype(np.uint8), "RGBA")
    im = im.resize((w, h), resample)
    out = np.asarray(im).astype(np.float32)
    a2 = out[..., 3:4] / 255.0
    out[..., :3] = np.where(a2 > 1e-4, out[..., :3] / np.maximum(a2, 1e-4), 0.0)
    return np.clip(out, 0, 255)


def save_png(rgba: np.ndarray, path: str) -> None:
    Image.fromarray(np.clip(rgba, 0, 255).astype(np.uint8), "RGBA").save(
        path, "PNG", compress_level=3
    )


def median_rows(a: np.ndarray, k: int = 5) -> np.ndarray:
    """逐行颜色做滑动中值平滑，抑制局部噪点。"""
    if k <= 1 or len(a) < k:
        return a
    pad = k // 2
    ap = np.pad(a, ((pad, pad), (0, 0)), mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(ap, k, axis=0)
    return np.median(win, axis=-1)


def label_components(mask: np.ndarray):
    """4 邻域连通域标记（等价于 Kotlin labelComponents）。"""
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    areas = [0]
    boxes = [(0, 0, 0, 0)]
    ys, xs = np.nonzero(mask)
    cur = 0
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if labels[sy, sx]:
            continue
        cur += 1
        labels[sy, sx] = cur
        q = deque([(sy, sx)])
        area = 0
        minx = maxx = sx
        miny = maxy = sy
        while q:
            y, x = q.popleft()
            area += 1
            if x < minx:
                minx = x
            if x > maxx:
                maxx = x
            if y < miny:
                miny = y
            if y > maxy:
                maxy = y
            if y > 0 and mask[y - 1, x] and not labels[y - 1, x]:
                labels[y - 1, x] = cur
                q.append((y - 1, x))
            if y + 1 < h and mask[y + 1, x] and not labels[y + 1, x]:
                labels[y + 1, x] = cur
                q.append((y + 1, x))
            if x > 0 and mask[y, x - 1] and not labels[y, x - 1]:
                labels[y, x - 1] = cur
                q.append((y, x - 1))
            if x + 1 < w and mask[y, x + 1] and not labels[y, x + 1]:
                labels[y, x + 1] = cur
                q.append((y, x + 1))
        areas.append(area)
        boxes.append((minx, miny, maxx, maxy))
    return labels, areas, boxes


def sdf_smooth_alpha(field: np.ndarray, thresh: float = 0.5,
                     aa_half_width: float = 0.65) -> np.ndarray:
    """
    分析式 SDF 水平集抗锯齿：把平滑标量场转成 1px 平滑边缘，
    等价于 UnifiedIconComposer.levelSetSmoothAlpha。
    """
    f = field.astype(np.float32)
    fp = np.pad(f, 1, mode="edge")
    gx = 0.5 * (fp[1:-1, 2:] - fp[1:-1, :-2])
    gy = 0.5 * (fp[2:, 1:-1] - fp[:-2, 1:-1])
    grad = np.maximum(0.04, np.sqrt(gx * gx + gy * gy))
    sdf = (f - thresh) / grad
    t = np.clip((sdf + aa_half_width) / max(0.15, 2.0 * aa_half_width), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def smoothstep(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def dilate_mask(mask: np.ndarray, r: int = 1) -> np.ndarray:
    out = mask.astype(bool)
    for _ in range(max(0, r)):
        p = np.pad(out, 1, mode="constant", constant_values=False)
        out = out | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]
    return out


def rounded_rect_mask(w: int, h: int, radius: int) -> np.ndarray:
    if radius <= 0:
        return np.ones((h, w), dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    r = float(radius)
    cx = np.clip(xx, r, w - r)
    cy = np.clip(yy, r, h - r)
    d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    return np.clip(r - d + 0.5, 0.0, 1.0).astype(np.float32)


def alpha_composite(dst: np.ndarray, src: np.ndarray, left: int, top: int) -> None:
    """把 src straight-alpha 叠加到 dst（原地）。"""
    sh, sw = src.shape[:2]
    dh, dw = dst.shape[:2]
    x0, y0 = max(0, left), max(0, top)
    x1, y1 = min(dw, left + sw), min(dh, top + sh)
    if x1 <= x0 or y1 <= y0:
        return
    sx0, sy0 = x0 - left, y0 - top
    s = src[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]
    d = dst[y0:y1, x0:x1]
    sa = s[..., 3:4] / 255.0
    da = d[..., 3:4] / 255.0
    oa = sa + da * (1 - sa)
    with np.errstate(invalid="ignore", divide="ignore"):
        rgb = (s[..., :3] * sa + d[..., :3] * da * (1 - sa)) / np.maximum(oa, 1e-6)
    d[..., :3] = np.where(oa > 0, rgb, 0)
    d[..., 3:4] = np.clip(oa * 255.0, 0, 255)
