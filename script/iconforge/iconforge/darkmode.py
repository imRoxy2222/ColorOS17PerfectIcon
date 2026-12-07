# -*- coding: utf-8 -*-
"""暗色适配：OKLCH 低对比度提亮、深色墨迹提亮、满幅插画压暗。"""

import numpy as np

from . import color as col
from . import imaging as im


def adapt_for_dark(fg: np.ndarray, plate_top, plate_bot, brand) -> np.ndarray:
    """输入/输出 RGBA float（HxWx4）。对应 adaptGlyphColorsForDark。"""
    rgb = fg[..., :3].copy()
    alpha = fg[..., 3] / 255.0
    vis = alpha >= 0.70

    L, C, _ = col.rgb_to_oklch(rgb)
    lum = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    chromatic = (C >= 0.048) & ~((L < 0.44) & (C < 0.095))
    white_like = (~chromatic) & (L > 0.85)
    dark_like = (~chromatic) & (L < 0.52)

    nvis = max(1, int(vis.sum()))
    white_ratio = float((white_like & vis).sum()) / nvis
    chrom_ratio = float((chromatic & vis).sum()) / nvis
    dark_ratio = float((dark_like & vis).sum()) / nvis
    has_dark_features = dark_ratio >= 0.020
    vivid_accent = int(((C >= 0.105) & (L >= 0.45) & vis).sum()) >= max(8, int(nvis * 0.022))
    native_dark_plate = col.luminance(plate_top) < 62.0

    if nvis == 0:
        return fg.copy()

    def brand_gradient():
        top_b, bot_b = col.harmonize_brand_for_dark_bg(brand)
        ys = np.arange(rgb.shape[0])[:, None] / max(1, rgb.shape[0] - 1)
        return (np.array(top_b)[None, None, :] * (1 - ys[..., None])
                + np.array(bot_b)[None, None, :] * ys[..., None])

    # 1) 白色字标 + 少量彩色点缀：白字染成品牌色亮色渐变，保留彩色点缀
    if brand is not None and vivid_accent and white_ratio > 0.78 and chrom_ratio < 0.16 \
            and not has_dark_features and not native_dark_plate:
        grad = brand_gradient()
        rgb = np.where((C < 0.065)[..., None], grad, rgb)
        return np.concatenate([rgb, fg[..., 3:4]], axis=2)

    p05, p50, p99 = _luminance_percentiles(lum, vis)
    # 2) 纯白/单色字标：整体染成品牌亮色（或浅灰）渐变
    if ((not native_dark_plate) and (not vivid_accent) and white_ratio > 0.72
            and chrom_ratio < 0.14 and not has_dark_features
            and ((p99 - p05) < 20 or (white_ratio > 0.80 and p50 > 248))):
        grad = brand_gradient()
        rgb = np.where((alpha > 0)[..., None], grad, rgb)
        return np.concatenate([rgb, fg[..., 3:4]], axis=2)

    # 3) 深色图章 + 白色挖空字母
    if dark_ratio > 0.70 and chrom_ratio < 0.15 and (p99 - p05) <= 28:
        grad = brand_gradient()
        rgb = np.where((alpha > 0)[..., None], grad, rgb)
        return np.concatenate([rgb, fg[..., 3:4]], axis=2)

    # 4) 常规多色 logo：先提亮深色墨迹，再做 OKLCH 低对比度补偿
    rgb = _lift_dark_ink(rgb, alpha, brand)
    boost_dim = (p95_ratio(lum, vis) < 0.16 and chrom_ratio > 0.45
                 and dim_chromatic_ratio(L, C, vis) > 0.60)
    rgb = col.harmonize_multi_color(rgb, boost_dim)
    return np.concatenate([rgb, fg[..., 3:4]], axis=2)


def harmonize_full_bleed(fg: np.ndarray) -> np.ndarray:
    """harmonizeFullBleedIllustration：满幅插画在暗色下整体压暗并收敛色度。"""
    rgb = fg[..., :3]
    L, C, h = col.rgb_to_oklch(rgb)
    L2 = np.clip(L * 0.94, 0.06, 0.94)
    C2 = np.where(C > 0.22, 0.22 + (C - 0.22) * 0.4, C)
    rgb2 = col.oklch_to_rgb(L2, C2, h)
    return np.concatenate([rgb2, fg[..., 3:4]], axis=2)


def _luminance_percentiles(lum, vis):
    vals = lum[vis]
    if vals.size == 0:
        return 128.0, 128.0, 128.0
    return (float(np.percentile(vals, 5)), float(np.percentile(vals, 50)),
            float(np.percentile(vals, 99)))


def p95_ratio(lum, vis):
    vals = lum[vis]
    if vals.size == 0:
        return 0.0
    return float(np.mean(vals > 145))


def dim_chromatic_ratio(L, C, vis):
    sel = vis & (C >= 0.048) & ~((L < 0.44) & (C < 0.095))
    if not np.any(sel):
        return 0.0
    return float(np.mean(L[sel] < 0.48))


def _lift_dark_ink(rgb: np.ndarray, alpha: np.ndarray, brand) -> np.ndarray:
    """liftStandaloneDarkInkComponents 的精简版：把独立的黑色/深色笔画提亮。"""
    L, C, _ = col.rgb_to_oklch(rgb)
    dark = (alpha > 0.22) & (C < 0.078) & (L < 0.54)
    if not np.any(dark):
        return rgb
    labels, areas, _ = im.label_components(dark)
    vis = alpha > 0.6
    total_vis = max(1, int(vis.sum()))
    white_body = float(((C < 0.048) & (L > 0.85) & vis).sum()) / total_vis >= 0.12

    top_brand, _ = col.harmonize_brand_for_dark_bg(brand)
    target = np.array(top_brand, dtype=np.float32)
    out = rgb.copy()
    lum = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]

    for c in range(1, len(areas)):
        area = areas[c]
        if area < 6:
            continue
        comp = labels == c
        # 边界外露比例：与透明区域相邻的周长占比
        pad = np.pad(comp, 1, mode="constant", constant_values=False)
        border = comp & (~pad[:-2, 1:-1] | ~pad[2:, 1:-1] | ~pad[1:-1, :-2] | ~pad[1:-1, 2:])
        transp_adj = comp & (((~pad[:-2, 1:-1]) & (alpha <= 0.19))
                             | ((~pad[2:, 1:-1]) & (alpha <= 0.19))
                             | ((~pad[1:-1, :-2]) & (alpha <= 0.19))
                             | ((~pad[1:-1, 2:]) & (alpha <= 0.19)))
        p_tot = int(border.sum())
        p_ext = int(transp_adj.sum())
        ext_ratio = p_ext / max(1, p_tot)
        if ext_ratio < 0.30 and area > 8500:
            continue
        if white_body and ext_ratio < 0.40:
            continue
        t_ink = np.clip(1.0 - (lum[comp] - 36.0) / 165.0, 0.0, 1.0)
        out[comp] = rgb[comp] * (1 - t_ink[:, None]) + target[None, :] * t_ink[:, None]
    return out
