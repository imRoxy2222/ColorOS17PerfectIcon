#!/usr/bin/env bash
# 用 .venv 内的 Python 运行（绕过 uv sync），并补齐 pip 安装的 CUDA/cuDNN 动态库。
# 用法：
#   ./gpu.sh -c "import onnxruntime as o; print(o.get_available_providers())"
#   PYTHONPATH=.. ./gpu.sh -m panel.core.adapt --adapt-only /tmp/icons
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$DIR/.venv"

gpu_hint() {
    cat >&2 <<'EOF'
[GPU] 要启用 GPU，请先装好 NVIDIA 驱动，然后在 script/iconforge 下执行：
[GPU]   uv pip uninstall onnxruntime onnxruntime-gpu
[GPU]   uv pip install "onnxruntime-gpu==1.32.0" --index-url https://mirrors.aliyun.com/pypi/simple/
[GPU]   uv pip install nvidia-cudnn-cu13 nvidia-cuda-runtime nvidia-curand --index-url https://mirrors.aliyun.com/pypi/simple/
EOF
}

if [ ! -x "$VENV/bin/python" ]; then
    if command -v uv >/dev/null 2>&1; then
        echo "未找到 $VENV/bin/python，首次运行会用 uv 安装基础依赖（CPU）。" >&2
        gpu_hint
        cd "$DIR"
        exec uv run python "$@"
    fi
    echo "未找到 $VENV/bin/python，请先在 script/iconforge 下执行 uv sync" >&2
    gpu_hint
    exit 1
fi

# pip 的 NVIDIA 运行库位于 site-packages/nvidia/*/lib
for lib in "$VENV"/lib/python*/site-packages/nvidia/*/lib; do
    if [ -d "$lib" ]; then
        export LD_LIBRARY_PATH="$lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    fi
done

cd "$DIR"

# 没有 CUDA 时继续执行会回退 CPU，提前把配置方法写进日志
if ! "$VENV/bin/python" - <<'PY' >/dev/null 2>&1
import sys
import onnxruntime as ort
sys.exit(0 if "CUDAExecutionProvider" in ort.get_available_providers() else 1)
PY
then
    echo "[GPU] 未检测到 CUDAExecutionProvider，本次将回退 CPU。" >&2
    gpu_hint
fi

exec "$VENV/bin/python" "$@"
