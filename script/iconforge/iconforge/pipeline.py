# -*- coding: utf-8 -*-
"""单图标处理流程与输出文件编排。"""

import os
import sys

import numpy as np
from PIL import Image

from . import darkmode
from . import imaging as im
from . import render
from .constants import (
    CAPSULE_RATIO, DARK_FLAT, MASTER, SAFE_RATIO, SIZE_1X2, SIZE_2X1, VP,
)
from .saliency import SaliencyEngine
from .segment import IconAnalysis, analyze


def process_icon(path: str, dry_run: bool = False, quiet: bool = False,
                 engine: SaliencyEngine | None = None,
                 use_saliency: bool = True, debug_mask: bool = False) -> IconAnalysis:
    """读取 icon.png，分析后在同目录写出 ART+ 与暗色素材。

    engine 由调用方创建并在整批中复用；传 None 或 use_saliency=False 时
    回退到纯启发式分割。
    """
    arr = np.asarray(Image.open(path).convert("RGBA")).astype(np.float32)
    alpha0 = arr[..., 3:4] / 255.0
    composed = arr[..., :3] * alpha0 + 255.0 * (1.0 - alpha0)
    rgb = im.resize_rgb(composed, VP)

    # 显著性模型用原图（长边上限 1536），避免先压到 342 再上采样丢细节
    sal_src = composed
    if max(composed.shape[:2]) > 1536:
        sal_src = im.resize_rgb(composed, 1536)
    sal = engine.predict(sal_src, VP) if (use_saliency and engine is not None) else None
    a = analyze(rgb, saliency=sal)
    a.saliency_used = sal is not None
    if a.fg is None:
        return a

    if dry_run:
        if not quiet:
            print(f"  cut={a.cut} split={a.split_x} illustration={a.illustration} "
                  f"saliency={a.saliency_used} "
                  f"plate={tuple(round(v) for v in a.plate_top)}->"
                  f"{tuple(round(v) for v in a.plate_bot)} tags={a.tags}")
        return a

    # ART+ 前景 / 背景
    fg_art_240 = render.render_glyph_tile(a.fg, 240, 240, SAFE_RATIO, a.illustration)
    fg_art_2x2 = render.render_glyph_tile(a.fg, MASTER, MASTER, SAFE_RATIO, a.illustration)
    fg_art_2x1 = render.render_glyph_tile(a.fg, *SIZE_2X1, CAPSULE_RATIO, a.illustration)
    fg_art_1x2 = render.render_glyph_tile(a.fg, *SIZE_1X2, CAPSULE_RATIO, a.illustration)

    if a.split_x is not None:
        bg_240 = render.split_plate(a, 240, 240)
        bg_2x2 = render.split_plate(a, MASTER, MASTER)
        bg_2x1 = render.split_plate(a, *SIZE_2X1)
        bg_1x2 = render.split_plate(a, *SIZE_1X2)
    else:
        bg_240 = render.plate_gradient(a.plate_top, a.plate_bot, 240, 240)
        bg_2x2 = render.plate_gradient(a.plate_top, a.plate_bot, MASTER, MASTER)
        bg_2x1 = render.plate_gradient(a.plate_top, a.plate_bot, *SIZE_2X1)
        bg_1x2 = render.plate_gradient(a.plate_top, a.plate_bot, *SIZE_1X2)

    # 暗色前景：满幅插画整体压暗；普通图标做 OKLCH 提亮与投影剥离
    if a.illustration:
        dark_fg = darkmode.harmonize_full_bleed(a.fg)
    else:
        dark_fg = darkmode.adapt_for_dark(a.fg, a.plate_top, a.plate_bot, a.brand)
    dark_240 = render.render_glyph_tile(dark_fg, 240, 240, SAFE_RATIO, a.illustration)
    dark_2x2 = render.render_glyph_tile(dark_fg, MASTER, MASTER, SAFE_RATIO, a.illustration)
    dark_2x1 = render.render_glyph_tile(dark_fg, *SIZE_2X1, CAPSULE_RATIO, a.illustration)
    dark_1x2 = render.render_glyph_tile(dark_fg, *SIZE_1X2, CAPSULE_RATIO, a.illustration)

    # nsd.png = #0F0F0F 底板 + 暗色前景
    nsd = np.zeros_like(dark_240)
    nsd[..., 0], nsd[..., 1], nsd[..., 2] = DARK_FLAT
    nsd[..., 3] = 255
    im.alpha_composite(nsd, dark_240, 0, 0)

    out_dir = os.path.dirname(os.path.abspath(path))
    files = {
        "recfg.png": fg_art_240,
        "recfg_1x2.png": fg_art_1x2,
        "recfg_2x1.png": fg_art_2x1,
        "recfg_2x2.png": fg_art_2x2,
        "recbg.png": bg_240,
        "recbg_1x2.png": bg_1x2,
        "recbg_2x1.png": bg_2x1,
        "recbg_2x2.png": bg_2x2,
        "nsd.png": nsd,
        "rec_night.png": dark_240,
        "rec_night_1x2.png": dark_1x2,
        "rec_night_2x1.png": dark_2x1,
        "rec_night_2x2.png": dark_2x2,
    }
    for name, img in files.items():
        im.save_png(img, os.path.join(out_dir, name))

    if debug_mask:
        _save_debug_mask(out_dir, rgb, a)

    if not quiet:
        print(f"  完成 {os.path.basename(out_dir)}: cut={a.cut} split={a.split_x} "
              f"illustration={a.illustration} saliency={a.saliency_used} tags={a.tags}")
    return a


ICON_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")


def _save_debug_mask(out_dir: str, rgb: np.ndarray, a: IconAnalysis) -> None:
    """输出原图 + 显著性热区 + alpha 轮廓，便于定位抠图问题。"""
    base = np.clip(rgb, 0, 255).astype(np.uint8)
    if a.saliency_map is not None:
        heat = np.clip(a.saliency_map, 0.0, 1.0)
        overlay = np.stack([heat * 255.0, np.zeros_like(heat), np.zeros_like(heat)], axis=2)
        base = np.clip(base.astype(np.float32) * 0.55 + overlay * 0.45, 0, 255).astype(np.uint8)
    alpha = a.fg[..., 3].astype(np.float32) / 255.0
    gy, gx = np.gradient(alpha)
    edge = (np.abs(gx) + np.abs(gy)) > 0.12
    base = base.copy()
    base[edge] = (0, 255, 0)
    Image.fromarray(base, "RGB").save(
        os.path.join(out_dir, "debug_mask.png"), "PNG", optimize=True
    )


def _find_icon(dirpath: str, files) -> str | None:
    """在一个应用目录里找 icon.png（优先）或 icon.jpg/webp/gif。"""
    if "icon.png" in files:
        return os.path.join(dirpath, "icon.png")
    for name in sorted(files):
        stem, ext = os.path.splitext(name)
        if stem.lower() == "icon" and ext.lower() in ICON_EXTS:
            return os.path.join(dirpath, name)
    return None


def collect_targets(paths) -> list:
    """把文件/目录参数展开成 icon.* 图片列表（兼容爬虫下载的 webp/jpg/gif）。"""
    out = []
    for p in paths:
        p = os.path.abspath(os.path.expanduser(p))
        if os.path.isdir(p):
            found = []
            for root, _dirs, files in os.walk(p):
                icon = _find_icon(root, files)
                if icon is not None:
                    found.append(icon)
            if found:
                out.extend(sorted(found))
            else:
                print(f"[跳过] 目录中没有 icon.*: {p}", file=sys.stderr)
        elif os.path.isfile(p):
            out.append(p)
        else:
            print(f"[跳过] 路径不存在: {p}", file=sys.stderr)
    return out
