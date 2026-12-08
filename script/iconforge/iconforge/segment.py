# -*- coding: utf-8 -*-
"""底板/横幅分析、主体抠图（UnifiedIconComposer.analyzeLayers 的 Python 版）。"""

import math
from collections import defaultdict

import numpy as np

from . import color as col
from . import imaging as im


class IconAnalysis:
    """一次分析的全部中间结果。"""

    def __init__(self):
        self.cut = None                 # 底部横幅剔除行（None 表示未检测到）
        self.split_x = None             # 左右双色底板分界（None 表示无）
        self.plate_top = (250, 251, 253)
        self.plate_bot = (245, 247, 250)
        self.left_top = None            # 双色底板左半
        self.left_bot = None
        self.right_top = None
        self.right_bot = None
        self.illustration = False       # 是否满幅插画（不抠主体）
        self.fg = None                  # HxWx4 float
        self.brand = None
        self.tags = []
        self.saliency_used = False      # 是否实际用上了显著性图
        self.saliency_map = None        # 342 画布上的显著性图（调试用）


def _detect_banner(rgb: np.ndarray, left: np.ndarray, right: np.ndarray):
    """检测整幅宽度的底部促销横幅，返回 (cut_y, debug_info) 或 (None, ...)。"""
    h = rgb.shape[0]
    step = np.zeros(h, dtype=np.float32)
    gap = 4
    for y in range(gap, h - gap):
        sl = col.rgb_dist(left[y + gap], left[y - gap])
        sr = col.rgb_dist(right[y + gap], right[y - gap])
        step[y] = min(sl, sr)

    y_start = int(h * 0.36)
    y_end = int(h * 0.86)
    if y_end <= y_start:
        return None, {}
    above = step[int(h * 0.06):int(h * 0.34)]
    stable_above = float(np.median(above)) < 26.0

    best_y, best_score, best_persist = None, 0.0, 0.0
    for y in range(y_start, y_end):
        jump = float(np.max(step[max(y - 2, 0):min(y + 3, h)]))
        if jump < 42.0:
            continue
        # 跳变上方作为“纯净底板”参考，横幅区域必须持续偏离该参考
        ry0 = max(0, y - int(h * 0.20))
        ry1 = max(ry0 + 1, y - 4)
        ref_l = np.median(left[ry0:ry1], axis=0)
        ref_r = np.median(right[ry0:ry1], axis=0)
        dev = np.minimum(np.linalg.norm(left[y:] - ref_l, axis=1),
                         np.linalg.norm(right[y:] - ref_r, axis=1))
        persist = float(np.mean(dev > 40.0))
        if persist < 0.72:
            continue
        pre = step[max(y - int(h * 0.18), 0):max(y - 3, 1)]
        pre_level = float(np.median(pre)) if pre.size else 0.0
        if pre_level > 34.0:
            continue
        if not stable_above and jump < 62.0:
            continue
        score = jump + 30.0 * persist - 0.6 * pre_level
        if score > best_score:
            best_score, best_y, best_persist = score, y, persist

    if best_y is None:
        return None, {}
    cut = best_y
    # 向上吞掉波浪/红边等过渡带（仍与上方底板明显不同才继续）
    limit = int(h * 0.30)
    while cut > limit:
        y = cut - 1
        d = min(col.rgb_dist(left[y], left[cut]), col.rgb_dist(right[y], right[cut]))
        if d > 30.0 and step[y] > 18.0:
            cut -= 1
        else:
            break
    return cut, {"jump": best_score, "persist": best_persist}


def _detect_split_plate(rgb: np.ndarray, left: np.ndarray, right: np.ndarray):
    """检测左右双色底板。返回 (split_x, 左色, 右色) 或 (None, None, None)。"""
    h, w = rgb.shape[:2]
    y0, y1 = int(h * 0.12), int(h * 0.46)
    lt = np.median(left[y0:y1], axis=0)
    rt = np.median(right[y0:y1], axis=0)
    if col.rgb_dist(lt, rt) < 70:
        return None, None, None
    # 左右两侧都必须接近“纯色”（对角渐变板不算双色板）
    if (np.mean(np.std(left[y0:y1], axis=0)) > 6 or np.mean(np.std(right[y0:y1], axis=0)) > 6
            or np.ptp(left[y0:y1], axis=0).max() > 20 or np.ptp(right[y0:y1], axis=0).max() > 20):
        return None, None, None
    y0, y1 = int(h * 0.10), int(h * 0.70)
    cols = np.median(rgb[y0:y1], axis=0)
    best_x, best_d = None, 0.0
    for x in range(int(w * 0.30), int(w * 0.70)):
        d = col.rgb_dist(cols[x - 2], cols[x + 2])
        if d > best_d:
            best_d, best_x = d, x
    if best_x is None or best_d < 60:
        return None, None, None
    return best_x, lt, rt


def _detect_card_mask(rgb: np.ndarray):
    """
    检测存储图标自带的圆角卡片：四角为纯白/纯黑留白，内部为彩色底板。
    返回与 rgb 同尺寸的 bool 掩码（卡片内部为 True），未检测到时返回 None。
    """
    h, w = rgb.shape[:2]
    corners = np.array([rgb[3, 3], rgb[3, w - 4], rgb[h - 4, 3], rgb[h - 4, w - 4]])
    if np.mean(np.std(corners, axis=0)) > 10:
        return None
    base = np.median(corners, axis=0)
    Lb, Cb, _ = col.rgb_to_lch(base)
    if not ((Lb > 0.92 and Cb < 0.045) or Lb < 0.08):
        return None
    inner = np.array([
        rgb[int(h * 0.14), int(w * 0.14)],
        rgb[int(h * 0.14), int(w * 0.86)],
        rgb[int(h * 0.86), int(w * 0.14)],
        rgb[int(h * 0.86), int(w * 0.86)],
    ])
    d = np.linalg.norm(inner - base, axis=1)
    if float(np.median(d)) < 35:
        return None
    radius = int(round(w * 0.225))
    yy, xx = np.mgrid[0:h, 0:w]
    r = float(radius)
    cx = np.clip(xx, r, w - r)
    cy = np.clip(yy, r, h - r)
    return ((xx - cx) ** 2 + (yy - cy) ** 2) <= (r + 1) ** 2


def _row_margins(rgb: np.ndarray, valid: np.ndarray):
    """在每行左右边缘（仅 valid 区域）取中位色，供背景建模/横幅检测使用。"""
    h, w = rgb.shape[:2]
    left = np.zeros((h, 3), np.float32)
    right = np.zeros((h, 3), np.float32)
    for y in range(h):
        lxs = np.nonzero(valid[y, :int(w * 0.30)])[0][:14]
        rxs = np.nonzero(valid[y, int(w * 0.70):])[0][-14:]
        left[y] = np.median(rgb[y, lxs], axis=0) if lxs.size else np.nan
        right[y] = np.median(rgb[y, int(w * 0.70) + rxs], axis=0) if rxs.size else np.nan
    for arr in (left, right):
        good = ~np.isnan(arr[:, 0])
        if not np.any(good):
            arr[:] = 255.0
        elif not np.all(good):
            idx = np.nonzero(good)[0]
            for ch in range(3):
                arr[:, ch] = np.interp(np.arange(h), idx, arr[idx, ch])
    return im.median_rows(left), im.median_rows(right)


def _fit_poly_background(rgb: np.ndarray, valid: np.ndarray, cut):
    """
    用顶部/左右边缘的纯净像素拟合低阶二维多项式，得到平滑的 2D 底板模型。
    比逐行左右插值更能贴合对角线渐变（如爱奇艺绿->紫）。
    """
    h, w = rgb.shape[:2]
    band = int(w * 0.08)
    known = np.zeros((h, w), dtype=bool)
    known[:band, :] = True
    known[:, :band] = True
    known[:, -band:] = True
    known &= valid
    if cut is not None:
        known[cut:] = False
    if int(known.sum()) < 200:
        known = valid.copy()
        if cut is not None:
            known[cut:] = False

    yy, xx = np.nonzero(known)
    step = max(1, len(yy) // 4000)
    yy, xx = yy[::step], xx[::step]
    fx = (xx / max(1, w - 1)) * 2.0 - 1.0
    fy = (yy / max(1, h - 1)) * 2.0 - 1.0

    def features(gx, gy, degree=4):
        return np.stack([(gx ** i) * (gy ** j)
                         for i in range(degree + 1)
                         for j in range(degree + 1 - i)], axis=1)

    A = features(fx, fy)
    vals = rgb[yy, xx].astype(np.float64)
    coef, *_ = np.linalg.lstsq(A, vals, rcond=None)
    res = np.linalg.norm(vals - A @ coef, axis=1)

    gx = (np.arange(w) / max(1, w - 1)) * 2.0 - 1.0
    gy = (np.arange(h) / max(1, h - 1)) * 2.0 - 1.0
    GX, GY = np.meshgrid(gx, gy)
    bg = np.clip((features(GX.ravel(), GY.ravel()) @ coef).reshape(h, w, 3), 0, 255)
    return bg.astype(np.float32), float(np.median(res))


def _detect_bottom_text_band(src_rgb: np.ndarray):
    """在满幅插画底部检测一排白色促销字，返回需要裁掉的行号（无则 None）。"""
    h, w = src_rgb.shape[:2]
    L, C, _ = col.rgb_to_oklch(src_rgb)
    white = (L > 0.72) & (C < 0.18)
    white[:int(h * 0.68)] = False
    if not white.any():
        return None
    _, areas, boxes = im.label_components(white)
    sel = [c for c in range(1, len(areas))
           if 60 <= areas[c] <= 0.02 * h * w and boxes[c][1] >= h * 0.68 and boxes[c][3] > h * 0.80]
    if len(sel) < 3:
        return None
    return max(0, min(boxes[c][1] for c in sel) - 4)


def analyze(src_rgb: np.ndarray, saliency: np.ndarray | None = None) -> IconAnalysis:
    """src_rgb: VP x VP x 3 float。saliency: 可选的 U²-Net 显著性图（0..1）。"""
    a = IconAnalysis()
    a.saliency_map = saliency
    h, w = src_rgb.shape[:2]

    card = _detect_card_mask(src_rgb)
    if card is not None:
        a.tags.append("圆角卡片留白")
        valid = card
    else:
        valid = np.ones((h, w), dtype=bool)
    left, right = _row_margins(src_rgb, valid)

    cut, _ = _detect_banner(src_rgb, left, right)
    a.cut = cut
    if cut is not None:
        a.tags.append("底部促销横幅")
        valid_bottom = cut
    else:
        valid_bottom = h

    # ---- 底板主色 ----
    def region_median(side_rows, y0, y1):
        y0 = max(0, min(h - 1, int(y0)))
        y1 = max(y0 + 1, min(h, int(y1)))
        return np.median(side_rows[y0:y1], axis=0)

    top_y0, top_y1 = int(h * 0.07), int(h * 0.22)
    bot_y0 = max(int(h * 0.30), valid_bottom - int(h * 0.24))
    bot_y1 = max(bot_y0 + 2, valid_bottom - int(h * 0.05))

    split_x, lt, rt = _detect_split_plate(src_rgb, left, right)
    if split_x is not None:
        a.split_x = split_x
        a.tags.append("左右双色底板")
        a.left_top = tuple(region_median(left, top_y0, top_y1))
        a.left_bot = tuple(region_median(left, bot_y0, bot_y1))
        a.right_top = tuple(region_median(right, top_y0, top_y1))
        a.right_bot = tuple(region_median(right, bot_y0, bot_y1))
        a.plate_top = a.left_top
        a.plate_bot = a.left_bot
    else:
        a.plate_top = tuple(np.median(
            np.concatenate([left[top_y0:top_y1], right[top_y0:top_y1]], axis=0), axis=0))
        a.plate_bot = tuple(np.median(
            np.concatenate([left[bot_y0:bot_y1], right[bot_y0:bot_y1]], axis=0), axis=0))

    # ---- 背景模型 ----
    sy0, sy1 = int(h * 0.05), int(h * 0.45)
    lr = np.linalg.norm(left[sy0:sy1] - right[sy0:sy1], axis=1)
    lr_med = float(np.median(lr)) if lr.size else 0.0
    side_std = float(np.mean(np.std(
        np.concatenate([left[sy0:sy1], right[sy0:sy1]]), axis=0))) if lr.size else 0.0

    def trend_residual(arr):
        sm = im.median_rows(arr, 15)
        return float(np.mean(np.std(arr[sy0:sy1] - sm[sy0:sy1], axis=0))) if lr.size else 0.0

    side_busy = (trend_residual(left) + trend_residual(right)) * 0.5 > 8.0 or side_std > 55.0

    if a.split_x is not None:
        bg = np.zeros_like(src_rgb)
        sx = a.split_x
        bg[:, :sx] = left[:, None, :]
        bg[:, sx:] = right[:, None, :]
    elif lr_med > 60.0:
        # 强对角渐变底板（如爱奇艺绿色->紫色）：用二维多项式拟合
        bg, _ = _fit_poly_background(src_rgb, valid, cut)
    else:
        xs = np.arange(w, dtype=np.float32) / max(1, w - 1)
        bg = left[:, None, :] * (1.0 - xs[None, :, None]) + right[:, None, :] * xs[None, :, None]
    a.illustration = (a.split_x is None) and side_busy
    if cut is not None:
        bg[cut:, :, :] = bg[max(cut - 1, 0), None, :, :]

    dist = np.linalg.norm(src_rgb - bg, axis=2)
    if a.illustration:
        a.tags.append("满幅插画")

    # ---- 主体 alpha ----
    if a.illustration:
        alpha = valid.astype(np.float32)
        if cut is not None:
            alpha[cut:] = 0.0
        promo_y = _detect_bottom_text_band(src_rgb)
        if promo_y is not None:
            alpha[promo_y:] = 0.0
            a.tags.append("底部促销字")
        fg_rgb = src_rgb.copy()
    else:
        lo, hi = 20.0, 66.0
        alpha = im.smoothstep((dist - lo) / (hi - lo))
        alpha[~valid] = 0.0
        if cut is not None:
            alpha[cut:] = 0.0
        if saliency is not None:
            alpha = _fuse_saliency(alpha, dist, saliency, valid, a)
        alpha = _clean_alpha(alpha, dist, a, saliency)
        alpha = _strip_bottom_pill(alpha, src_rgb, valid)
        alpha = _strip_bottom_promo(alpha, src_rgb, valid, a)
        fg_rgb = np.clip(bg + (src_rgb - bg) / np.maximum(alpha[..., None], 0.35), 0, 255)

    # 边缘 SDF 平滑（细结构区域用更窄的抗锯齿，避免细线被磨掉）
    if a.illustration:
        alpha_s = alpha
    else:
        alpha_s = im.sdf_smooth_alpha(alpha, 0.5, 0.65)
        if saliency is not None:
            protect = (saliency > 0.45) & (alpha > 0.12)
            if protect.any():
                sharp = im.sdf_smooth_alpha(alpha, 0.5, 0.45)
                alpha_s = np.where(protect, sharp, alpha_s)
        fg_rgb = np.clip(bg + (src_rgb - bg) / np.maximum(alpha_s[..., None], 0.35), 0, 255)
    alpha_s[~valid] = 0.0
    fg_rgb = np.where(alpha_s[..., None] > 0.01, fg_rgb, 0)

    a.fg = np.concatenate([fg_rgb, (alpha_s * 255.0)[..., None]], axis=2)
    # 品牌色：优先取底板主色（对应 Kotlin vibrantOrNull(bgInfo.medColor)），
    # 白色字标也能继承软件主题色；底板无彩色时才从前景提取。
    a.brand = _vibrant_or_none(_plate_color(a)) or _extract_brand(fg_rgb, alpha_s)
    return a


def _plate_color(a: IconAnalysis):
    """底板代表色：双色底板取四角中位，否则取上下主色的中位。"""
    cols = [a.plate_top, a.plate_bot]
    if a.left_top is not None:
        cols += [a.left_top, a.left_bot or a.left_top,
                 a.right_top or a.plate_top, a.right_bot or a.plate_bot]
    return tuple(np.median(np.asarray(cols, dtype=np.float64), axis=0))


def _vibrant_or_none(rgb):
    """vibrantOrNull：色度足够且亮度在可见范围时返回整数 RGB，否则 None。"""
    if rgb is None:
        return None
    L, C, _ = col.rgb_to_lch(np.clip(rgb, 0, 255))
    if C >= 0.042 and 0.15 <= L <= 0.93:
        return tuple(int(round(float(v))) for v in np.clip(rgb, 0, 255))
    return None


def _fuse_saliency(alpha: np.ndarray, dist: np.ndarray, sal: np.ndarray,
                   valid: np.ndarray, a: IconAnalysis) -> np.ndarray:
    """把显著性图与色差 alpha 融合（模型越强，规则可以越信任模型）。"""
    s = np.clip(sal, 0.0, 1.0)
    # 1) 显著性支持的低对比度主体细节（电视外框、浅色描边等）
    detail = im.smoothstep((dist - 6.0) / 30.0) * im.smoothstep((s - 0.10) / 0.45)
    alpha = np.maximum(alpha, 0.92 * detail * valid)

    # 1b) 高置信前景：恢复浅色文字/细描边
    strong = (s > 0.85) & (dist > 10.0) & valid
    alpha = np.where(strong & (alpha < 0.75), 0.75, alpha)

    # 2) 大面积“高色差但完全不被显著性支持”的促销背景（快手火苗、极速版紫色角）。
    #    只在前景候选区域内统计，并避开主主体邻域，防止吃掉抗锯齿边缘。
    low_sal = (s < 0.06) & (dist < 220.0) & valid
    main = alpha > 0.55
    if main.any():
        low_sal &= ~im.dilate_mask(main, 3)
    cand = (alpha > 0.18) & low_sal
    if cand.any():
        labels, areas, _ = im.label_components(cand)
        h, w = alpha.shape
        sums = np.bincount(labels.ravel(), weights=alpha.ravel(), minlength=len(areas))
        suppress = np.zeros((h, w), dtype=bool)
        for c in range(1, len(areas)):
            if areas[c] <= 0.008 * h * w:
                continue
            if sums[c] / max(1, areas[c]) < 0.55:
                continue
            suppress |= labels == c
            a.tags.append("显著性抑制背景块")
        if suppress.any():
            alpha = np.where(suppress & (alpha < 0.95), alpha * 0.10, alpha)

    # 3) 显著性高但色差很小的像素：给温和下限，避免主体内部被挖空
    soft = (s > 0.72) & (dist > 18.0) & valid
    alpha = np.where(soft & (alpha < 0.55), 0.55, alpha)
    return np.clip(alpha, 0.0, 1.0)


def _clean_alpha(alpha: np.ndarray, dist: np.ndarray, a: IconAnalysis,
                 sal: np.ndarray | None = None) -> np.ndarray:
    """剔除噪声、底部促销字/小贴纸，保留主体。"""
    mask = alpha > 0.12
    if not mask.any():
        return alpha
    labels, areas, boxes = im.label_components(mask)
    if not areas[1:]:
        return alpha
    h, w = alpha.shape
    mean_sal = None
    if sal is not None:
        sums = np.bincount(labels.ravel(), weights=np.clip(sal, 0.0, 1.0).ravel(),
                           minlength=len(areas))
        mean_sal = sums / np.maximum(np.asarray(areas, dtype=np.float64), 1.0)
    # 主主体优先选择位于画面上 60% 的连通域，避免把底部整条促销横幅误当成主体
    upper_ids = [c for c in range(1, len(areas)) if boxes[c][1] < h * 0.60]
    if upper_ids:
        if mean_sal is not None:
            main_c = max(upper_ids, key=lambda c: areas[c] * (0.45 + 0.55 * mean_sal[c]))
        else:
            main_c = max(upper_ids, key=lambda c: areas[c])
    else:
        main_c = 1 + int(np.argmax(areas[1:]))
    main_area = max(1, areas[main_c])
    main_box = boxes[main_c]
    total = sum(areas[1:])
    keep = np.zeros(len(areas), dtype=bool)
    keep[0] = True
    for c in range(1, len(areas)):
        area = areas[c]
        if area < max(8, total * 0.0012):
            continue
        minx, miny, maxx, maxy = boxes[c]
        comp = labels == c
        # 弱对比小噪点/投影丢弃；但模型高置信的细线/文字要保留
        if c != main_c and float(dist[comp].max()) < 52.0 and area < 0.01 * h * w:
            salient_thin = (mean_sal is not None and mean_sal[c] > 0.45
                            and float(dist[comp].max()) > 18.0)
            if not salient_thin:
                continue
        # 横幅边缘残留的细长高光/波浪线
        if (c != main_c and miny > h * 0.70
                and (maxy - miny + 1) <= max(6, int(h * 0.05))):
            continue
        # 整条底部促销横幅（宽、扁、独立的色带）
        if (c != main_c and miny > h * 0.62 and (maxx - minx + 1) > w * 0.55
                and (maxy - miny + 1) < h * 0.32):
            a.tags.append("底部促销横幅块")
            continue
        # 底部促销文字
        if (a.cut is None and miny > h * 0.72 and area < main_area * 0.16
                and maxy > h * 0.80 and miny > main_box[3] + 2):
            a.tags.append("底部促销字")
            continue
        # 底部活动胶囊 / 横幅文字
        if (c != main_c and miny > h * 0.62 and area < main_area * 0.45
                and (miny > main_box[3] + 3 or maxx <= main_box[0] + 2 or minx >= main_box[2] - 2)):
            a.tags.append("底部促销内容")
            continue
        # 极扁的横向装饰条
        if (a.cut is None and miny > h * 0.80 and (maxy - miny + 1) < h * 0.05
                and area < main_area * 0.10):
            a.tags.append("底部广告条")
            continue
        keep[c] = True
    return np.where(keep[labels], alpha, 0.0).astype(np.float32)


def _strip_bottom_pill(alpha: np.ndarray, rgb: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """
    底部“领现金”之类的红/橙活动胶囊：即使它与主体连通，也按高饱和暖色连通块
    定位，再把胶囊内部的红底与白色文字一起去掉（不整块矩形，避免误伤主体）。
    """
    h, w = alpha.shape
    L, C, hue = col.rgb_to_oklch(rgb)
    warm = (C > 0.08) & (L > 0.20) & ((np.abs(hue) < 1.35) | (hue > 5.6)) & valid
    warm[:int(h * 0.54)] = False
    if not warm.any():
        return alpha
    labels, areas, boxes = im.label_components(warm)
    white = (L > 0.66) & (C < 0.14) & valid
    out = alpha.copy()
    max_area = 0.10 * h * w
    for c in range(1, len(areas)):
        area = areas[c]
        if area < 100 or area > max_area:
            continue
        minx, miny, maxx, maxy = boxes[c]
        if miny < h * 0.54:
            continue
        if (maxx - minx + 1) < w * 0.04 or (maxy - miny + 1) < h * 0.015:
            continue
        pad = 3
        region = np.zeros((h, w), dtype=bool)
        region[max(0, miny - pad):maxy + 1 + pad, max(0, minx - pad):maxx + 1 + pad] = True
        # 只有真正“胶囊大小”的暖色块才连同内部白字一起去掉；
        # 大面积渐变角落只去掉暖色像素本身，避免误伤白色字标。
        pill_like = (maxx - minx + 1) < w * 0.55 and (maxy - miny + 1) < h * 0.30
        remove = region & ((labels == c) | (white & pill_like))
        out[im.dilate_mask(remove, 1)] = 0.0
    return out


def _strip_bottom_promo(alpha: np.ndarray, rgb: np.ndarray,
                        valid: np.ndarray, a: IconAnalysis) -> np.ndarray:
    """删除底部 25% 内、与主体分离的促销条/文字块（不再限定暖色）。"""
    h, w = alpha.shape
    labels, areas, boxes = im.label_components(alpha > 0.12)
    if len(areas) <= 1:
        return alpha
    upper = [c for c in range(1, len(areas)) if boxes[c][1] < h * 0.60]
    if not upper:
        return alpha
    main_c = max(upper, key=lambda c: areas[c])
    main_box = boxes[main_c]
    L, C, _ = col.rgb_to_oklch(rgb)
    white = (L > 0.68) & (C < 0.16) & valid
    out = alpha.copy()
    max_area = 0.08 * h * w
    for c in range(1, len(areas)):
        if c == main_c:
            continue
        area = areas[c]
        if area < 30 or area > max_area:
            continue
        minx, miny, maxx, maxy = boxes[c]
        if miny < h * 0.75:
            continue
        comp = labels == c
        sat_frac = float(np.mean(C[comp] > 0.10))
        white_frac = float(np.mean(white[comp]))
        if sat_frac < 0.25 and white_frac < 0.20:
            continue
        # 与主体横向大面积重叠且起点在主主体内部时，可能是主体底部的字标，保守保留
        overlap = min(maxx, main_box[2]) - max(minx, main_box[0])
        width = maxx - minx + 1
        if width > 0 and overlap / width > 0.85 and miny < main_box[3]:
            continue
        out[im.dilate_mask(comp, 1)] = 0.0
        a.tags.append("底部促销内容")
    return out


def _extract_brand(fg_rgb: np.ndarray, alpha: np.ndarray):
    """从主体中取最鲜艳、占比最高的品牌色。"""
    sel = alpha > 0.75
    if not np.any(sel):
        return None
    px = fg_rgb[sel]
    L, C, h = col.rgb_to_oklch(px.reshape(-1, 1, 3))
    L, C, h = L.ravel(), C.ravel(), h.ravel()
    good = C > 0.09
    if not np.any(good):
        return None
    buckets = defaultdict(list)
    for i in np.nonzero(good)[0]:
        buckets[int((h[i] + math.pi) / (2 * math.pi) * 12) % 12].append(i)
    idx = np.array(max(buckets.values(), key=len))
    top = idx[np.argsort(C[idx])[-max(1, len(idx) // 5):]]
    rgb = np.median(px[top], axis=0)
    Ls, Cs, hs = col.rgb_to_lch(rgb)
    return col.lch_to_rgb(min(max(Ls, 0.55), 0.72), max(Cs, 0.10), hs)
