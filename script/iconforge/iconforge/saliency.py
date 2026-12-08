# -*- coding: utf-8 -*-
"""U²-Net / IS-Net / BiRefNet 显著性分割（ONNX Runtime）。

对应 Kotlin 端 OnnxSalientSegmenter，并扩展到 1024 输入的高分辨率模型：
  * 输入按模型声明尺寸缩放（squash），ImageNet mean/std 归一化，NCHW float32；
  * 取第一个输出：
      - U²-Net / IS-Net：min-max 归一化；
      - BiRefNet：输出为 logits，先 sigmoid，再做 1%/99% 分位拉伸；
  * 双线性上采样回工作画布（默认 342）。

默认使用 BiRefNet-lite（1024 输入，约 224MB，MIT），首次运行自动下载并校验；
也可用别名 isnet / u2net / u2netp，或直接传 ONNX 文件路径。
"""

import hashlib
import os
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

FALLBACK_SIZE = 320
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
ASSETS = Path(__file__).resolve().parent / "assets"


@dataclass(frozen=True)
class ModelSpec:
    alias: str
    filename: str
    size: int
    sha256: str
    input_size: int
    urls: tuple
    postprocess: str = "minmax"  # minmax | sigmoid


MODEL_SPECS = {
    "u2netp": ModelSpec(
        alias="u2netp",
        filename="u2netp.onnx",
        size=4609510,
        sha256="59068186b4b7227042cba4182fb0bbd0ae61f1ea24173a0feae9f04c797022b7",
        input_size=320,
        urls=(
            "https://ghfast.top/https://raw.githubusercontent.com/zopulus/colorosicons/"
            "main/app/src/main/assets/u2netp.onnx",
            "https://gh-proxy.com/https://raw.githubusercontent.com/zopulus/colorosicons/"
            "main/app/src/main/assets/u2netp.onnx",
            "https://raw.gitmirror.com/zopulus/colorosicons/main/app/src/main/assets/u2netp.onnx",
            "https://raw.githubusercontent.com/zopulus/colorosicons/main/"
            "app/src/main/assets/u2netp.onnx",
        ),
    ),
    "u2net": ModelSpec(
        alias="u2net",
        filename="u2net.onnx",
        size=175997641,
        sha256="8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491",
        input_size=320,
        urls=(
            "https://ghfast.top/https://github.com/danielgatis/rembg/releases/download/"
            "v0.0.0/u2net.onnx",
            "https://gh-proxy.com/https://github.com/danielgatis/rembg/releases/download/"
            "v0.0.0/u2net.onnx",
            "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx",
        ),
    ),
    "isnet": ModelSpec(
        alias="isnet",
        filename="isnet-general-use.onnx",
        size=176213804,
        sha256="4c56bbc21588459dda11efba5a4a8ee163969da109ae170fb1988c1c2ea4a90a",
        input_size=1024,
        urls=(
            "https://hf-mirror.com/x-Liola-x/isnet-general-use-onnx/resolve/main/"
            "isnet-general-use.onnx",
            "https://huggingface.co/x-Liola-x/isnet-general-use-onnx/resolve/main/"
            "isnet-general-use.onnx",
            "https://ghproxy.net/github.com/danielgatis/rembg/releases/download/"
            "v0.0.0/isnet-general-use.onnx",
            "https://ghfast.top/https://github.com/danielgatis/rembg/releases/download/"
            "v0.0.0/isnet-general-use.onnx",
        ),
    ),
    "birefnet-lite": ModelSpec(
        alias="birefnet-lite",
        filename="birefnet-lite.onnx",
        size=224005088,
        sha256="5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333",
        input_size=1024,
        urls=(
            "https://hf-mirror.com/onnx-community/BiRefNet_lite-ONNX/resolve/main/"
            "onnx/model.onnx",
            "https://huggingface.co/onnx-community/BiRefNet_lite-ONNX/resolve/main/"
            "onnx/model.onnx",
        ),
        postprocess="sigmoid",
    ),
}

DEFAULT_ALIAS = "isnet"
DEFAULT_MODEL = ASSETS / MODEL_SPECS[DEFAULT_ALIAS].filename


def spec_for_path(path: Path) -> ModelSpec | None:
    return next((s for s in MODEL_SPECS.values() if s.filename == path.name), None)


def resolve_model_path(explicit: str | None = None) -> Path:
    value = explicit or os.environ.get("ICONFORGE_U2NET_MODEL") or DEFAULT_ALIAS
    spec = MODEL_SPECS.get(value)
    if spec is not None:
        return ASSETS / spec.filename
    return Path(value).expanduser().resolve()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_model(target: Path, verbose: bool = False) -> bool:
    """按文件名匹配内置权重清单，下载并校验后落盘。"""
    spec = spec_for_path(target)
    if spec is None:
        return False
    urls = []
    custom = os.environ.get("ICONFORGE_U2NET_URL")
    if custom:
        urls.append(custom)
    urls.extend(spec.urls)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False

    tmp = target.with_name(target.name + ".part")
    for url in urls:
        try:
            if verbose:
                print(f"[显著性] 下载 {target.name}（约 {spec.size // 1048576}MB）: {url}")
            with urllib.request.urlopen(url, timeout=60) as response, open(tmp, "wb") as out:
                total = int(response.headers.get("Content-Length") or spec.size)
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
                            print(f"\r[显著性]   {pct:3d}%  {done // 1048576:4d}/"
                                  f"{total // 1048576}MB", end="", flush=True)
                            next_pct = (pct // 10 + 1) * 10
            if verbose:
                print()
            actual_size = tmp.stat().st_size
            if spec.size and actual_size != spec.size:
                tmp.unlink(missing_ok=True)
                if verbose:
                    print(f"[显著性] 大小不符（{actual_size} != {spec.size}），尝试下一个镜像")
                continue
            if spec.sha256 and _sha256_file(tmp) != spec.sha256:
                tmp.unlink(missing_ok=True)
                if verbose:
                    print("[显著性] 校验失败，尝试下一个镜像")
                continue
            tmp.replace(target)
            if verbose:
                print(f"[显著性] 模型已保存到 {target}")
            return True
        except Exception as e:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            if verbose:
                print(f"[显著性] 下载失败：{e}")
    return False


def ensure_model(model: str | None = None, verbose: bool = False) -> Path:
    """解析别名并确保权重已下载/校验，返回本地路径。"""
    path = resolve_model_path(model)
    if not path.is_file():
        _download_model(path, verbose)
    return path


def _preferred_providers(ort) -> list[str]:
    """有 GPU/加速 provider 时优先使用，最后兜底 CPU。"""
    available = set(ort.get_available_providers())
    order = ("CUDAExecutionProvider", "ROCMExecutionProvider",
             "CoreMLExecutionProvider", "DmlExecutionProvider")
    return [name for name in order if name in available] + ["CPUExecutionProvider"]


class SaliencyEngine:
    """惰性加载的显著性推理器。线程内共享 session。"""

    def __init__(self, model_path: str | None = None, verbose: bool = False,
                 intra_threads: int = 4):
        self.model_path = resolve_model_path(model_path)
        self.spec = spec_for_path(self.model_path)
        self.verbose = verbose
        self.intra_threads = max(1, int(intra_threads))
        self._session = None
        self._input_name = None
        self._output_name = None
        self._input_h = self.spec.input_size if self.spec else FALLBACK_SIZE
        self._input_w = self._input_h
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
                    print(f"[显著性] 未启用：onnxruntime 不可用（{e}）")
                return None
            if not self.model_path.is_file():
                if not _download_model(self.model_path, self.verbose):
                    self._failed = True
                    if self.verbose:
                        print(f"[显著性] 未启用：模型不存在 {self.model_path}"
                              "（可设置 ICONFORGE_U2NET_MODEL 或 ICONFORGE_U2NET_URL）")
                    return None
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = self.intra_threads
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
                    print(f"[显著性] 加载失败：{last_error}")
                return None
            self._input_name = self._session.get_inputs()[0].name
            self._output_name = self._session.get_outputs()[0].name
            # 输入可能是固定尺寸，也可能是动态尺寸（'?'），动态时回退到模型默认值
            shape = list(self._session.get_inputs()[0].shape)
            if len(shape) == 4:
                if isinstance(shape[2], int) and shape[2] > 0:
                    self._input_h = int(shape[2])
                if isinstance(shape[3], int) and shape[3] > 0:
                    self._input_w = int(shape[3])
            if self.verbose:
                used = ", ".join(self._session.get_providers())
                print(f"[显著性] 已启用 {self.model_path.name} "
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
            map_ = np.asarray(raw, dtype=np.float32)
            while map_.ndim > 2:
                map_ = map_[0]
            if self.spec is not None and self.spec.postprocess == "sigmoid":
                map_ = 1.0 / (1.0 + np.exp(-np.clip(map_, -30.0, 30.0)))
                lo, hi = np.percentile(map_, 1.0), np.percentile(map_, 99.0)
                map_ = np.clip((map_ - lo) / max(1e-5, hi - lo), 0.0, 1.0)
            else:
                lo, hi = float(map_.min()), float(map_.max())
                map_ = (map_ - lo) / max(1e-5, hi - lo)
            return _bilinear_to(map_, target_size)
        except Exception as e:  # noqa: BLE001
            if self.verbose:
                print(f"[显著性] 推理失败，回退启发式：{e}")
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
