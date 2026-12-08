#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键爬取排行榜图标并生成 ColorOS 图标素材。

流程：
    1. 调用「自动爬取排行榜应用图标.py」交互式爬取 OPPO 榜单图标；
    2. 对每个下载到的应用目录运行 iconforge，生成
       recbg / recfg / rec_night（含 1x2 / 2x1 / 2x2）与 nsd.png；
    3. 可选 --install：把生成的素材复制到
       my_product/media/theme/uxicons/hdpi/<包名>/（nsd 不需要）。

用法：
    cd script/iconforge
    uv sync
    uv run python 一键爬取并适配.py
    uv run python 一键爬取并适配.py -o /tmp/oppo_icons
    uv run python 一键爬取并适配.py --adapt-only /tmp/oppo_icons/OPPO
    uv run python 一键爬取并适配.py --install --no-saliency

依赖安装（首次）：
    cd script/iconforge && uv sync
"""

import argparse
import shutil
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent      # script/iconforge
SCRIPT_DIR = BASE.parent                    # script
REPO = SCRIPT_DIR.parent                    # 仓库根目录
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(SCRIPT_DIR))

import 自动爬取排行榜应用图标 as crawler  # noqa: E402
from iconforge.pipeline import collect_targets, process_icon  # noqa: E402
from iconforge.saliency import SaliencyEngine  # noqa: E402

THEME_HDPI = REPO / "my_product" / "media" / "theme" / "uxicons" / "hdpi"
INSTALL_GLOBS = ("recbg*.png", "recfg*.png", "rec_night*.png")


def install_assets(app_dirs) -> int:
    """把生成好的 rec* 素材复制进模块图标目录，返回复制的应用数。"""
    copied = 0
    for app_dir in app_dirs:
        pkg = app_dir.name
        if "." not in pkg:
            continue
        target = THEME_HDPI / pkg
        target.mkdir(parents=True, exist_ok=True)
        files = [p for pattern in INSTALL_GLOBS for p in app_dir.glob(pattern)]
        for src in files:
            shutil.copy2(src, target / src.name)
        copied += 1
        print(f"  已安装 {pkg}（{len(files)} 个文件）")
    return copied


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="爬取排行榜图标并生成 ColorOS 图标素材",
    )
    parser.add_argument("-o", "--output", default="/tmp/crawl_out",
                        help="爬取输出目录，默认 /tmp/crawl_out")
    parser.add_argument("--adapt-only", nargs="+", metavar="DIR",
                        help="跳过爬取，直接处理已有目录")
    parser.add_argument("--install", action="store_true",
                        help="把生成的素材复制到 my_product/.../uxicons/hdpi/<包名>/")
    parser.add_argument("--no-saliency", action="store_true",
                        help="关闭显著性分割，仅使用启发式")
    parser.add_argument("--debug-mask", action="store_true",
                        help="额外输出 debug_mask.png（显著性热区 + alpha 轮廓）")
    parser.add_argument("--model", default=None,
                        help="模型别名 isnet/birefnet-lite/u2net/u2netp "
                             "或 ONNX 路径（默认 isnet，自动下载）")
    parser.add_argument("--dry-run", action="store_true", help="只分析，不写素材")
    parser.add_argument("--quiet", action="store_true", help="只输出错误")
    args = parser.parse_args(argv)

    if args.adapt_only:
        roots = [str(Path(p).expanduser()) for p in args.adapt_only]
    else:
        output = str(Path(args.output).expanduser())
        print(f"爬取输出目录: {output}")
        try:
            code = crawler.main(["-o", output])
        except KeyboardInterrupt:
            print("\n已取消。")
            return 130
        if code != 0:
            return code
        roots = [output]

    targets = collect_targets(roots)
    if not targets:
        print("没有找到可处理的 icon.* 图片", file=sys.stderr)
        return 1

    use_saliency = not args.no_saliency
    engine = SaliencyEngine(args.model, verbose=not args.quiet) if use_saliency else None

    failed = 0
    app_dirs = []
    for index, path in enumerate(targets, 1):
        if not args.quiet:
            print(f"[{index}/{len(targets)}] 处理 {path}")
        try:
            process_icon(path, dry_run=args.dry_run, quiet=args.quiet,
                         engine=engine, use_saliency=use_saliency,
                         debug_mask=args.debug_mask)
            app_dirs.append(Path(path).parent)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[失败] {path}: {e}", file=sys.stderr)

    if args.install and not args.dry_run and app_dirs:
        print(f"复制素材到 {THEME_HDPI}")
        count = install_assets(app_dirs)
        print(f"已安装 {count} 个应用；别忘了运行"
              " python3 script/检查图标适配.py 检查 XML 登记。")

    print(f"完成：成功 {len(targets) - failed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
