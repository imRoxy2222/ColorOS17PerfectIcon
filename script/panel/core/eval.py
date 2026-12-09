#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A/B 评测：用不同显著性模型跑同一批图标，生成对比报告。

用法（在 script/iconforge 下；日常请用面板「评测 → 模型评测」）：
    PYTHONPATH=.. uv run python -m panel.core.eval --apps ../../my_product/media/theme/uxicons/hdpi --limit 30
    PYTHONPATH=.. uv run python -m panel.core.eval --apps crawl_out/OPPO --models isnet,birefnet-lite,u2net

输出：
    crawl_out_eval/<模型>/<包名>/        每个模型的 13 个素材
    crawl_out_eval/report.html           对比报告（缩略图 + 指标）
    crawl_out_eval/metrics.json          原始指标
"""

import argparse
import html
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

ICONFORGE = Path(__file__).resolve().parents[2] / "iconforge"
sys.path.insert(0, str(ICONFORGE))

from iconforge import imaging as im  # noqa: E402
from iconforge.pipeline import collect_targets, process_icon  # noqa: E402
from iconforge.saliency import SaliencyEngine  # noqa: E402


def _metrics(app_dir: Path) -> dict:
    fg = np.asarray(Image.open(app_dir / "recfg.png").convert("RGBA"))
    alpha = fg[..., 3].astype(np.float32) / 255.0
    coverage = float((alpha > 0.03).mean())
    labels, areas, _ = im.label_components(alpha > 0.03)
    h = alpha.shape[0]
    bottom = float((alpha[int(h * 0.75):] > 0.03).mean())
    gy, gx = np.gradient(alpha)
    edge = float((np.abs(gx) + np.abs(gy) > 0.08).mean())
    edge_density = edge / max(1e-4, coverage)

    night = np.asarray(Image.open(app_dir / "rec_night.png").convert("RGBA"))
    opaque = night[..., 3] > 8
    if opaque.any():
        px = night[..., :3][opaque]
        white = float((px > 235).all(axis=1).mean())
    else:
        white = 1.0
    return {
        "coverage": round(coverage, 4),
        "components": len(areas) - 1,
        "bottom_ratio": round(bottom, 4),
        "edge_density": round(edge_density, 4),
        "white_ratio": round(white, 4),
    }


def _report(out: Path, models: list, results: dict, dir_names: dict) -> None:
    style = """
    body{font-family:-apple-system,'Noto Sans SC',sans-serif;background:#111;color:#ddd;margin:24px}
    h1,h2{color:#fff} table{border-collapse:collapse;width:100%;margin:12px 0 28px}
    th,td{border:1px solid #333;padding:6px 8px;font-size:13px;text-align:left}
    th{background:#1c1c1c;position:sticky;top:0} tr:nth-child(even){background:#161616}
    img{width:96px;height:96px;object-fit:contain;background:#000;border:1px solid #333}
    .num{font-variant-numeric:tabular-nums;color:#9fd}
    """
    parts = ["<!doctype html><meta charset='utf-8'><title>iconforge A/B 报告</title>",
             f"<style>{style}</style><h1>iconforge 模型 A/B 报告</h1>"]
    for model in models:
        rows = results[model]
        if not rows:
            parts.append(f"<h2>{html.escape(model)}（无结果）</h2>")
            continue
        avg = {k: np.mean([r[k] for r in rows]) for k in
               ("coverage", "bottom_ratio", "edge_density", "white_ratio")}
        parts.append(f"<h2>{html.escape(model)}　覆盖 {avg['coverage']:.3f}　"
                     f"底部 {avg['bottom_ratio']:.3f}　边缘密度 {avg['edge_density']:.3f}　"
                     f"近白 {avg['white_ratio']:.3f}</h2>")
        parts.append("<table><tr><th>应用</th><th>icon</th><th>recfg</th>"
                     "<th>rec_night</th><th>覆盖</th><th>连通域</th><th>底部</th>"
                     "<th>边缘密度</th><th>近白</th><th>耗时(s)</th></tr>")
        for r in rows:
            rel = f"{dir_names[model]}/{r['app']}"
            parts.append(
                f"<tr><td>{html.escape(r['app'])}</td>"
                f"<td><img src='{rel}/icon.png'></td>"
                f"<td><img src='{rel}/recfg.png'></td>"
                f"<td><img src='{rel}/rec_night.png'></td>"
                f"<td class='num'>{r['coverage']:.3f}</td>"
                f"<td class='num'>{r['components']}</td>"
                f"<td class='num'>{r['bottom_ratio']:.3f}</td>"
                f"<td class='num'>{r['edge_density']:.3f}</td>"
                f"<td class='num'>{r['white_ratio']:.3f}</td>"
                f"<td class='num'>{r['seconds']:.2f}</td></tr>")
        parts.append("</table>")
    (out / "report.html").write_text("\n".join(parts), encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="对比不同显著性模型的抠图结果")
    parser.add_argument("--apps", nargs="+", required=True, help="包含 */icon.* 的目录")
    parser.add_argument("--models", default="birefnet-lite,isnet,u2net",
                        help="逗号分隔的模型别名或 ONNX 路径")
    parser.add_argument("--limit", type=int, default=0, help="每个模型最多评测多少个应用")
    parser.add_argument("--out", default=str(ICONFORGE / "crawl_out_eval"), help="评测输出目录")
    args = parser.parse_args(argv)

    targets = collect_targets(args.apps)
    if args.limit > 0:
        targets = targets[:args.limit]
    if not targets:
        print("没有找到 icon.* 图片", file=sys.stderr)
        return 1

    out = Path(args.out).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    results = {}
    dir_names = {}

    for model in models:
        engine = SaliencyEngine(model, verbose=True)
        model_dir = out / engine.model_path.stem
        dir_names[model] = model_dir.name
        print(f"\n=== {model} -> {model_dir} ===")
        rows = []
        for index, path in enumerate(targets, 1):
            path = Path(path)
            app = path.parent.name
            dest = model_dir / app
            if dest.exists():
                shutil.rmtree(dest)
            dest.mkdir(parents=True)
            shutil.copy2(path, dest / path.name)
            started = time.time()
            try:
                process_icon(str(dest / path.name), quiet=True, engine=engine,
                             use_saliency=True)
            except Exception as e:  # noqa: BLE001
                print(f"[失败] {app}: {e}", file=sys.stderr)
                continue
            seconds = time.time() - started
            row = {"app": app, "seconds": round(seconds, 3)}
            row.update(_metrics(dest))
            rows.append(row)
            print(f"[{index}/{len(targets)}] {app}  {seconds:.2f}s  "
                  f"覆盖 {row['coverage']:.3f}  底部 {row['bottom_ratio']:.3f}")
        results[model] = rows

    (out / "metrics.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    _report(out, models, results, dir_names)
    print(f"\n报告: {out / 'report.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
