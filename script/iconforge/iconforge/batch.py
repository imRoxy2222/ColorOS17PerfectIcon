# -*- coding: utf-8 -*-
"""批量处理：进程池并行，避免 GIL 限制。

每个 worker 在初始化时创建一个 SaliencyEngine，并在整个批次中复用；
父进程只负责分发任务和打印进度，不创建 CUDA session。
"""

import multiprocessing as mp
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

from .pipeline import process_icon
from .saliency import SaliencyEngine, ensure_model

_WORKER_ENGINE = None


def _has_cuda() -> bool:
    try:
        import onnxruntime as ort
        return "CUDAExecutionProvider" in ort.get_available_providers()
    except Exception:  # noqa: BLE001
        return False


def default_jobs(use_saliency: bool = True) -> int:
    """GPU 默认 3 路（实测 4 路接近 6GB 显存且无额外收益），纯 CPU 最多 8 路。"""
    cpus = os.cpu_count() or 1
    cap = 3 if (use_saliency and _has_cuda()) else 8
    return max(1, min(cap, cpus - 1 if cpus > 1 else 1))


def _init_worker(model, use_saliency: bool) -> None:
    global _WORKER_ENGINE
    _WORKER_ENGINE = (
        SaliencyEngine(model, verbose=False, intra_threads=1) if use_saliency else None
    )


def _worker_run(task):
    path, dry_run, debug_mask = task
    started = time.time()
    try:
        a = process_icon(
            path, dry_run=dry_run, quiet=True,
            engine=_WORKER_ENGINE, use_saliency=_WORKER_ENGINE is not None,
            debug_mask=debug_mask,
        )
        return {
            "path": path, "ok": True, "seconds": time.time() - started,
            "tags": list(a.tags), "illustration": a.illustration, "cut": a.cut,
            "error": None,
        }
    except Exception as e:  # noqa: BLE001
        return {
            "path": path, "ok": False, "seconds": time.time() - started,
            "tags": [], "illustration": False, "cut": None, "error": repr(e),
        }


def run_batch(targets, *, model=None, use_saliency: bool = True, jobs: int = 0,
              dry_run: bool = False, quiet: bool = False,
              debug_mask: bool = False):
    """处理一批 icon.*，返回 (成功数, 失败数, 成功路径列表)。"""
    targets = [str(t) for t in targets]
    total = len(targets)
    if total == 0:
        return 0, 0, []
    if jobs <= 0:
        jobs = default_jobs(use_saliency)
    jobs = max(1, min(jobs, total))

    if not quiet:
        kind = "GPU" if (use_saliency and _has_cuda()) else "CPU"
        print(f"并行 {jobs} 个进程（{kind}），共 {total} 个图标")
        if kind == "GPU" and jobs > 3:
            print("提示：每个 GPU worker 约占用 400MB 显存，jobs > 3 可能 OOM")

    if jobs == 1:
        engine = SaliencyEngine(model, verbose=not quiet) if use_saliency else None
        ok = failed = 0
        succeeded = []
        for index, path in enumerate(targets, 1):
            if not quiet:
                print(f"[{index}/{total}] 处理 {path}")
            try:
                process_icon(
                    path, dry_run=dry_run, quiet=quiet, engine=engine,
                    use_saliency=use_saliency, debug_mask=debug_mask,
                )
                ok += 1
                succeeded.append(path)
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"[失败] {path}: {e}", file=sys.stderr)
        return ok, failed, succeeded

    if use_saliency:
        path = ensure_model(model, verbose=not quiet)
        if not path.is_file():
            print("[显著性] 模型不可用，改用启发式", file=sys.stderr)
            use_saliency = False

    ctx = mp.get_context("spawn")
    ok = failed = 0
    succeeded = []
    with ProcessPoolExecutor(
        max_workers=jobs, mp_context=ctx,
        initializer=_init_worker, initargs=(model, use_saliency),
    ) as executor:
        futures = [
            executor.submit(_worker_run, (path, dry_run, debug_mask))
            for path in targets
        ]
        for index, future in enumerate(as_completed(futures), 1):
            try:
                result = future.result()
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"[失败] worker 异常: {e}", file=sys.stderr)
                continue
            if not result["ok"]:
                failed += 1
                print(f"[失败] {result['path']}: {result['error']}", file=sys.stderr)
                continue
            ok += 1
            succeeded.append(result["path"])
            if not quiet:
                print(f"[{index}/{total}] 完成 {result['path']} "
                      f"({result['seconds']:.2f}s)")
                if dry_run:
                    print(f"  illustration={result['illustration']} "
                          f"tags={result['tags']}")
    return ok, failed, succeeded
