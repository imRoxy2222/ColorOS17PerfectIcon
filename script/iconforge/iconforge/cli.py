# -*- coding: utf-8 -*-
"""命令行入口。

用法（在 script/iconforge 下；日常请用面板「采集与生成 → 处理单个图标」）：
    uv run python -m iconforge.cli path/to/icon.png
    uv run python -m iconforge.cli path/to/视频播放              # 递归处理 */icon.*
    uv run python -m iconforge.cli --dry-run icon.png           # 只分析不写文件
    uv run python -m iconforge.cli --no-saliency dir            # 关闭 U²-Net，仅用启发式
"""

import argparse
import sys

from .batch import run_batch
from .pipeline import collect_targets


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="coloros-icon",
        description="ColorOS 图标工坊离线版：从 icon.png 生成 recbg/recfg 与 rec_night/nsd 素材",
    )
    parser.add_argument("paths", nargs="+", help="icon.png 文件，或包含 */icon.* 的目录")
    parser.add_argument("--dry-run", action="store_true", help="只分析，不写文件")
    parser.add_argument("--quiet", action="store_true", help="只输出错误")
    parser.add_argument("--no-saliency", action="store_true",
                        help="关闭显著性分割，仅使用启发式")
    parser.add_argument("--debug-mask", action="store_true",
                        help="额外输出 debug_mask.png（显著性热区 + alpha 轮廓）")
    parser.add_argument("--model", default=None,
                        help="模型别名 isnet/birefnet-lite/u2net/u2netp "
                             "或 ONNX 路径（默认 isnet，自动下载）")
    parser.add_argument("--jobs", type=int, default=0,
                        help="并行进程数，0=自动（GPU 默认 3，CPU 默认最多 8）")
    ns = parser.parse_args(argv)

    targets = collect_targets(ns.paths)
    if not targets:
        print("没有找到可处理的 icon.png", file=sys.stderr)
        return 1

    _, failed, _ = run_batch(
        targets, model=ns.model, use_saliency=not ns.no_saliency,
        jobs=ns.jobs, dry_run=ns.dry_run, quiet=ns.quiet,
        debug_mask=ns.debug_mask,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
