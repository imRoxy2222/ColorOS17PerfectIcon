# -*- coding: utf-8 -*-
"""版式渲染：主体缩放居中、底板渐变、双色底板。"""

import numpy as np
from PIL import Image

from . import color as col
from . import imaging as im
from .constants import VP
from .segment import IconAnalysis


def glyph_bbox(alpha: np.ndarray, thresh: float = 8.0):
    ys, xs = np.nonzero(alpha > thresh)
    if ys.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def render_glyph_tile(fg: np.ndarray, out_w: int, out_h: int,
                      ratio: float, illustration: bool = False) -> np.ndarray:
    """把 342 主体放到透明画布中，按安全区缩放并居中。"""
    box = glyph_bbox(fg[..., 3])
    canvas = np.zeros((out_h, out_w, 4), dtype=np.float32)
    if box is None:
        return canvas

    x0, y0, x1, y1 = box
    crop = fg[y0:y1, x0:x1]

    if illustration:
        # 满幅插画：填满整个画布（2x2/1x1），胶囊里用圆角徽章
        if out_w == out_h:
            target_w, target_h = out_w, out_h
        else:
            sz = int(min(out_w, out_h) * ratio)
            target_w = target_h = sz
    else:
        target = (out_w if out_w == out_h else min(out_w, out_h)) * ratio
        target_w = target_h = target

    cw = max(1, x1 - x0)
    ch = max(1, y1 - y0)
    sc = min(target_w / cw, target_h / ch)
    dw = max(1, int(round(cw * sc)))
    dh = max(1, int(round(ch * sc)))
    resized = im.resize_rgba_premultiplied(crop, dw, dh, Image.BICUBIC)

    if illustration and out_w != out_h:
        # 胶囊 / 长条中的插画加圆角，避免方形生硬
        radius = int(min(dw, dh) * 0.225)
        resized[..., 3] *= im.rounded_rect_mask(dw, dh, radius)

    im.alpha_composite(canvas, resized, (out_w - dw) // 2, (out_h - dh) // 2)
    return canvas


def plate_gradient(top, bot, w: int, h: int) -> np.ndarray:
    """buildCleanGradientPlate：OKLCH 校正后按 sRGB 线性插值。"""
    Lt, Ct, ht = col.rgb_to_lch(top)
    Lb, Cb, hb = col.rgb_to_lch(bot)
    if col.rgb_dist_sq(top, bot) < 120:
        c0 = np.array(col.lch_to_rgb(min(max(Lt + 0.02, 0.08), 0.99), Ct * 0.97, ht), np.float32)
        c1 = np.array(col.lch_to_rgb(min(max(Lt - 0.02, 0.06), 0.97), Ct, ht), np.float32)
    else:
        c0 = np.array(col.lch_to_rgb(min(max(Lt, 0.08), 0.99), Ct, ht), np.float32)
        c1 = np.array(col.lch_to_rgb(min(max(Lb, 0.06), 0.98), Cb, hb), np.float32)
    t = (np.arange(h, dtype=np.float32) / max(1, h - 1))[:, None, None]
    rows = c0[None, None, :] * (1 - t) + c1[None, None, :] * t
    out = np.repeat(rows, w, axis=1)
    return np.concatenate([out, np.full((h, w, 1), 255.0, np.float32)], axis=2)


def split_plate(a: IconAnalysis, w: int, h: int) -> np.ndarray:
    lt = a.left_top or a.plate_top
    lb = a.left_bot or a.plate_bot
    rt = a.right_top or a.plate_top
    rb = a.right_bot or a.plate_bot
    sx = int(round(w * (a.split_x / VP))) if a.split_x else w // 2
    return np.concatenate([plate_gradient(lt, lb, sx, h),
                           plate_gradient(rt, rb, w - sx, h)], axis=1)
