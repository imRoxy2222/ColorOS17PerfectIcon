# -*- coding: utf-8 -*-
"""iconforge —— ColorOS 图标工坊的离线 Python 复刻。

输入一张扁平化 icon.png（可能带底部促销横幅），输出 ColorOS 17 风格的分层素材：
ART+（recbg/recfg）与暗色（rec_night/nsd）。

模块划分：
    constants  输出尺寸/颜色常量
    imaging    缩放、连通域、SDF 抗锯齿、alpha 合成
    color      OKLCH 颜色数学
    segment    底板/横幅分析、主体抠图
    darkmode   暗色适配
    render     版式与底板渲染
    pipeline   单图标流程与文件写出
    cli        命令行入口
"""

from .pipeline import process_icon

__version__ = "0.1.0"
__all__ = ["process_icon"]
