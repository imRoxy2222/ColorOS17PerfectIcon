#!/usr/bin/env bash
# 用 .venv 内的 Python 运行（绕过 uv sync），并补齐 pip 安装的 CUDA/cuDNN 动态库。
# 用法：
#   ./gpu.sh -c "import onnxruntime as o; print(o.get_available_providers())"
#   PYTHONPATH=.. ./gpu.sh -m panel.core.adapt --adapt-only /tmp/icons
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$DIR/.venv"

if [ ! -x "$VENV/bin/python" ]; then
    if command -v uv >/dev/null 2>&1; then
        echo "未找到 $VENV/bin/python，回退到 uv run（CPU）" >&2
        cd "$DIR"
        exec uv run python "$@"
    fi
    echo "未找到 $VENV/bin/python，请先在 script/iconforge 下执行 uv sync" >&2
    exit 1
fi

# pip 的 NVIDIA 运行库位于 site-packages/nvidia/*/lib
for lib in "$VENV"/lib/python*/site-packages/nvidia/*/lib; do
    if [ -d "$lib" ]; then
        export LD_LIBRARY_PATH="$lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    fi
done

cd "$DIR"
exec "$VENV/bin/python" "$@"
