# -*- coding: utf-8 -*-
"""U²-Net 系列显著性分割（ONNX Runtime，CPU）。

对应 Kotlin 端 OnnxSalientSegmenter：
  * 输入按模型声明的尺寸缩放（u2netp / u2net 均为 320x320），
    ImageNet mean/std 归一化，NCHW float32；
  * 取第一个输出做 min-max 归一化；
  * 双线性上采样回工作画布（默认 342）。

默认使用完整版 u2net.onnx（约 168MB，效果更好），首次运行自动下载并校验 sha256；
可用 --model 指定其他 U²-Net 权重，或用 u2netp.onnx 换回 4.6MB 小模型。
"""

import hashlib
import os
import threading
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

FALLBACK_SIZE = 320
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
DEFAULT_MODEL = Path(__file__).resolve().parent / "assets" / "u2net.onnx"

# 权重不随仓库提交，首次运行按文件名识别并自动下载（国内镜像优先）。
MODEL_SPECS = {
    "u2net.onnx": {
        "sha256": "8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491",
        "size": 175997641,
        "urls": (
            "https://ghfast.top/https://github.com/danielgatis/rembg/releases/download/"
            "v0.0.0/u2net.onnx",
            "https://gh-proxy.com/https://github.com/danielgatis/rembg/releases/download/"
            "v0.0.0/u2net.onnx",
            "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx",
        ),
    },
    "u2netp.onnx": {
        "sha256": "59068186b4b7227042cba4182fb0bbd0ae61f1ea24173a0feae9f04c797022b7",
        "size": 4609510,
        "urls": (
            "https://ghfast.top/https://raw.githubusercontent.com/zopulus/colorosicons/"
            "main/app/src/main/assets/u2netp.onnx",
            "https://gh-proxy.com/https://raw.githubusercontent.com/zopulus/colorosicons/"
            "main/app/src/main/assets/u2netp.onnx",
            "https://raw.gitmirror.com/zopulus/colorosicons/main/app/src/main/assets/u2netp.onnx",
            "https://raw.githubusercontent.com/zopulus/colorosicons/main/"
            "app/src/main/assets/u2netp.onnx",
        ),
    },
}


def resolve_model_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_path = os.environ.get("ICONFORGE_U2NET_MODEL")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return DEFAULT_MODEL


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_model(target: Path, verbose: bool = False) -> bool:
    """按文件名匹配内置权重清单，下载并校验后落盘。"""
    spec = MODEL_SPECS.get(target.name)
    if spec is None:
        return False
    urls = []
    custom = os.environ.get("ICONFORGE_U2NET_URL")
    if custom:
        urls.append(custom)
    urls.extend(spec["urls"])
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False

    tmp = target.with_name(target.name + ".part")
    for url in urls:
        try:
            if verbose:
                print(f"[U²-Net] 下载 {target.name}（约 {spec['size'] // 1048576}MB）: {url}")
            with urllib.request.urlopen(url, timeout=60) as response, open(tmp, "wb") as out:
                total = int(response.headers.get("Content-Length") or spec["size"])
                done = 0
                next_pct = 10
                while True:
                    chunk = response.read(1 << 18)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if verbose and total > 0:
                        pct = min(100, done * 100 // total)
                        if pct >= next_pct:
                            print(f"\r[U²-Net]   {pct:3d}%  {done // 1048576:4d}/"
                                  f"{total // 1048576}MB", end="", flush=True)
                            next_pct = (pct // 10 + 1) * 10
            if verbose:
                print()
            if tmp.stat().st_size != spec["size"] or _sha256_file(tmp) != spec["sha256"]:
                tmp.unlink(missing_ok=True)
                if verbose:
                    print("[U²-Net] 校验失败，尝试下一个镜像")
                continue
            tmp.replace(target)
            if verbose:
                print(f"[U²-Net] 模型已保存到 {target}")
            return True
        except Exception as e:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            if verbose:
                print(f"[U²-Net] 下载失败：{e}")
    return False


def _preferred_providers(ort) -> list[str]:
    """有 GPU/加速 provider 时优先使用，最后兜底 CPU。"""
    available = set(ort.get_available_providers())
    order = ("CUDAExecutionProvider", "ROCMExecutionProvider",
             "CoreMLExecutionProvider", "DmlExecutionProvider")
    return [name for name in order if name in available] + ["CPUExecutionProvider"]


class SaliencyEngine:
    """惰性加载的 U²-Net 推理器。线程内共享 session。"""

    def __init__(self, model_path: str | None = None, verbose: bool = False):
        self.model_path = resolve_model_path(model_path)
        self.verbose = verbose
        self._session = None
        self._input_name = None
        self._output_name = None
        self._input_h = FALLBACK_SIZE
        self._input_w = FALLBACK_SIZE
        self._lock = threading.Lock()
        self._failed = False

    @property
    def available(self) -> bool:
        return self.model_path.is_file() and not self._failed

    def _ensure_session(self):
        if self._session is not None or self._failed:
            return self._session
        with self._lock:
            if self._session is not None or self._failed:
                return self._session
            try:
                import onnxruntime as ort
            except Exception as e:  # noqa: BLE001
                self._failed = True
                if self.verbose:
                    print(f"[U²-Net] 未启用：onnxruntime 不可用（{e}）")
                return None
            if not self.model_path.is_file():
                if not _download_model(self.model_path, self.verbose):
                    self._failed = True
                    if self.verbose:
                        print(f"[U²-Net] 未启用：模型不存在 {self.model_path}"
                              "（可设置 ICONFORGE_U2NET_MODEL 或 ICONFORGE_U2NET_URL）")
                    return None
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 1))
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
            last_error = None
            for providers in (_preferred_providers(ort), ["CPUExecutionProvider"]):
                try:
                    self._session = ort.InferenceSession(
                        str(self.model_path), sess_options=opts, providers=providers
                    )
                    break
                except Exception as e:  # noqa: BLE001
                    last_error = e
            if self._session is None:
                self._failed = True
                if self.verbose:
                    print(f"[U²-Net] 加载失败：{last_error}")
                return None
            self._input_name = self._session.get_inputs()[0].name
            self._output_name = self._session.get_outputs()[0].name
            # 输入可能是固定尺寸，也可能是动态尺寸（'?'），动态时回退到 320
            shape = list(self._session.get_inputs()[0].shape)
            if len(shape) == 4:
                if isinstance(shape[2], int) and shape[2] > 0:
                    self._input_h = int(shape[2])
                if isinstance(shape[3], int) and shape[3] > 0:
                    self._input_w = int(shape[3])
            if self.verbose:
                used = ", ".join(self._session.get_providers())
                print(f"[U²-Net] 已启用 {self.model_path.name} "
                      f"({self._input_w}x{self._input_h}) [{used}]")
            return self._session

    def predict(self, rgb: np.ndarray, target_size: int) -> np.ndarray | None:
        """rgb: HxWx3 float 0..255 -> target_size² 的显著性图（0..1）。"""
        session = self._ensure_session()
        if session is None:
            return None
        try:
            small = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), "RGB").resize(
                (self._input_w, self._input_h), Image.BILINEAR
            )
            x = np.asarray(small).astype(np.float32) / 255.0
            x = (x - IMAGENET_MEAN) / IMAGENET_STD
            x = np.transpose(x, (2, 0, 1))[None, ...].astype(np.float32)
            raw = session.run([self._output_name], {self._input_name: x})[0]
            raw = np.asarray(raw, dtype=np.float32)
            raw = raw.reshape(raw.shape[-2], raw.shape[-1])
            lo, hi = float(raw.min()), float(raw.max())
            raw = (raw - lo) / max(1e-5, hi - lo)
            return _bilinear_to(raw, target_size)
        except Exception as e:  # noqa: BLE001
            if self.verbose:
                print(f"[U²-Net] 推理失败，回退启发式：{e}")
            return None


def _bilinear_to(src: np.ndarray, size: int) -> np.ndarray:
    """角点对齐双线性上采样到 size x size。"""
    sh, sw = src.shape
    if (sh, sw) == (size, size):
        return src.astype(np.float32, copy=True)
    ys = np.arange(size, dtype=np.float32) * ((sh - 1) / max(1, size - 1))
    xs = np.arange(size, dtype=np.float32) * ((sw - 1) / max(1, size - 1))
    y0 = np.floor(ys).astype(np.int32).clip(0, sh - 1)
    x0 = np.floor(xs).astype(np.int32).clip(0, sw - 1)
    y1 = np.minimum(sh - 1, y0 + 1)
    x1 = np.minimum(sw - 1, x0 + 1)
    wy = (ys - y0)[:, None]
    wx = (xs - x0)[None, :]
    top = src[np.ix_(y0, x0)] * (1 - wx) + src[np.ix_(y0, x1)] * wx
    bot = src[np.ix_(y1, x0)] * (1 - wx) + src[np.ix_(y1, x1)] * wx
    return (top * (1 - wy) + bot * wy).astype(np.float32)
