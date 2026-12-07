# -*- coding: utf-8 -*-
"""输出规格常量（与 ColorOS 图标工坊 Kotlin 端保持一致）。"""

VP = 342                 # 内部工作画布（ColorOS 72dp viewport @ 4.75x）
MASTER = 704             # 2x2 主画布
SIZE_240 = 240
SIZE_2X1 = (820, 240)
SIZE_1X2 = (240, 820)
SAFE_RATIO = 0.72        # 1x1 / 2x2 主体安全区比例
CAPSULE_RATIO = 0.64     # 胶囊/长条里主体占比（对应 targetBox≈154/240）

DARK_FLAT = (15, 15, 15)         # nsd.png 底板 #0F0F0F
DARK_GRAD_TOP = (56, 56, 56)     # ColorOS 官方暗色渐变 #383838
DARK_GRAD_BOTTOM = (21, 21, 21)  # -> #151515

PNG_ART = (
    "recbg.png", "recbg_1x2.png", "recbg_2x1.png", "recbg_2x2.png",
    "recfg.png", "recfg_1x2.png", "recfg_2x1.png", "recfg_2x2.png",
)
PNG_DARK = (
    "nsd.png",
    "rec_night.png", "rec_night_1x2.png", "rec_night_2x1.png", "rec_night_2x2.png",
)
