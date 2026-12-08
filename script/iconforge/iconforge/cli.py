# -*- coding: utf-8 -*-
"""命令行入口。

用法：
    python3 run.py path/to/icon.png
    python3 run.py path/to/视频播放              # 递归处理 */icon.*
    python3 run.py --dry-run icon.png           # 只分析不写文件
    python3 run.py --no-saliency dir            # 关闭 U²-Net，仅用启发式
"""

import argparse
import sys

from .pipeline import collect_targets, process_icon
from .saliency import SaliencyEngine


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
    ns = parser.parse_args(argv)

    targets = collect_targets(ns.paths)
    if not targets:
        print("没有找到可处理的 icon.png", file=sys.stderr)
        return 1

    use_saliency = not ns.no_saliency
    engine = SaliencyEngine(ns.model, verbose=not ns.quiet) if use_saliency else None

    failed = 0
    for path in targets:
        try:
            if not ns.quiet:
                print(f"处理 {path}")
            process_icon(path, dry_run=ns.dry_run, quiet=ns.quiet,
                         engine=engine, use_saliency=use_saliency,
                         debug_mask=ns.debug_mask)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[失败] {path}: {e}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
