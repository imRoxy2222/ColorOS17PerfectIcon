# -*- coding: utf-8 -*-
"""OKLCH 颜色工具与暗色品牌色推导（ColorMath.kt 的 numpy 版本）。"""

import numpy as np


def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * (c ** (1.0 / 2.4)) - 0.055)


def rgb_to_oklch(rgb: np.ndarray):
    """rgb float 0..255, shape HxWx3 -> L, C, h(rad)。"""
    c = srgb_to_linear(np.asarray(rgb, dtype=np.float64) / 255.0)
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_ = np.cbrt(l)
    m_ = np.cbrt(m)
    s_ = np.cbrt(s)
    L = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    A = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    B = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return L, np.sqrt(A * A + B * B), np.arctan2(B, A)


def oklch_to_rgb(L, C, h) -> np.ndarray:
    """L/C/h -> rgb float 0..255。"""
    A = C * np.cos(h)
    B = C * np.sin(h)
    l_ = L + 0.3963377774 * A + 0.2158037573 * B
    m_ = L - 0.1055613458 * A - 0.0638541728 * B
    s_ = L - 0.0894841775 * A - 1.2914855480 * B
    l = l_ * l_ * l_
    m = m_ * m_ * m_
    s = s_ * s_ * s_
    r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    b = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return np.stack([
        linear_to_srgb(r) * 255.0,
        linear_to_srgb(g) * 255.0,
        linear_to_srgb(b) * 255.0,
    ], axis=-1)


def rgb_to_lch(rgb):
    L, C, h = rgb_to_oklch(np.asarray(rgb, dtype=np.float64).reshape(1, 1, 3))
    return float(L[0, 0]), float(C[0, 0]), float(h[0, 0])


def lch_to_rgb(L: float, C: float, h: float):
    out = oklch_to_rgb(np.float64(L), np.float64(C), np.float64(h))
    return tuple(int(round(float(v))) for v in np.clip(out, 0, 255))


def rgb_dist(a, b) -> float:
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    return float(np.linalg.norm(a - b))


def rgb_dist_sq(a, b) -> float:
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    return float(np.sum((a - b) ** 2))


def luminance(rgb) -> float:
    r, g, b = rgb
    return 0.299 * r + 0.587 * g + 0.114 * b


def harmonize_brand_for_dark_bg(brand):
    """ColorMath.harmonizeBrandForDarkBg"""
    if brand is None:
        return (242, 245, 250), (206, 213, 224)
    L, C, h = rgb_to_lch(brand)
    if C < 0.036:
        return (242, 245, 250), (206, 213, 224)
    tuned_c = min(max(C, 0.105), 0.185)
    base_l = min(max(L, 0.71), 0.84)
    top = lch_to_rgb(min(base_l + 0.04, 0.91), tuned_c * 0.95, h)
    bot = lch_to_rgb(max(base_l - 0.035, 0.65), tuned_c, h)
    guard = 0

    def contrast(c1, c2):
        def rl(c):
            r, g, b = [v / 255.0 for v in c]
            r, g, b = srgb_to_linear(np.array([r, g, b]))
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        l1, l2 = rl(c1), rl(c2)
        return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)

    while contrast(bot, (15, 15, 15)) < 4.8 and guard < 8:
        base_l = min(base_l + 0.03, 0.90)
        top = lch_to_rgb(min(base_l + 0.03, 0.92), tuned_c * 0.93, h)
        bot = lch_to_rgb(base_l, tuned_c * 0.97, h)
        guard += 1
    return top, bot


def harmonize_multi_color(rgb: np.ndarray, boost_dim: bool) -> np.ndarray:
    """ColorMath.harmonizeMultiColorPixel 的向量化版本。"""
    L, C, h = rgb_to_oklch(rgb)
    out_L = L.copy()

    m = (C >= 0.055) & (L < 0.50) & boost_dim
    if np.any(m):
        t = np.clip((C - 0.055) / 0.055, 0, 1)
        lifted = 0.46 + (L / 0.50) * 0.16
        out_L = np.where(m, L * (1 - t) + lifted * t, out_L)

    m2 = (C >= 0.085) & (L < 0.48) & (h >= 3.65) & (h <= 5.25) & ~m
    if np.any(m2):
        t = np.clip((C - 0.085) / 0.050, 0, 1)
        lifted = 0.47 + (L / 0.48) * 0.11
        out_L = np.where(m2, L * (1 - t) + lifted * t, out_L)

    m3 = (C >= 0.135) & (L < 0.55) & ((h < 0.58) | (h > 5.95)) & ~m & ~m2
    if np.any(m3):
        t = np.clip((C - 0.135) / 0.045, 0, 1)
        lifted = 0.56 + (L / 0.55) * 0.10
        out_L = np.where(m3, L * (1 - t) + lifted * t, out_L)

    out_C = np.where(C > 0.22, 0.22 + (C - 0.22) * 0.42, C)
    out_L = np.clip(out_L, 0.0, 0.995)
    return oklch_to_rgb(out_L, out_C, h)
