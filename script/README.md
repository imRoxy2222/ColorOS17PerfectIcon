# script 脚本目录

本目录放两类脚本：

- 模块维护脚本：`检查图标适配.py`、`生成图标去重清单.py`、`删除图标适配.py`、
  `打包成magisk模块.py`、`推送到手机.py`（用法见仓库根 README）。
- **iconforge**：爬取排行榜图标并自动生成 ColorOS 图标素材的 Python 工程，
  完整内容在 [iconforge/](iconforge/) 子目录中。

## iconforge：爬取榜单 + 生成图标素材

### 目录结构

```text
script/
├── README.md
├── 自动爬取排行榜应用图标.py      # OPPO 榜单爬虫（交互式）
├── 检查图标适配.py / 生成图标去重清单.py / ...
└── iconforge/                     # 图标素材生成工程
    ├── iconforge/                 # Python 包（分析、抠图、暗色、渲染、显著性）
    ├── 一键爬取并适配.py           # 入口：爬取 → 生成素材
    ├── run.py                     # 入口：直接处理已有 icon.png / 目录
    ├── pyproject.toml
    ├── uv.lock
    ├── NOTICE                     # 第三方组件许可说明
    └── .venv/                     # uv 创建，不提交
```

### 环境准备

需要 Python ≥ 3.10 和 [uv](https://github.com/astral-sh/uv)：

```bash
cd script/iconforge
uv sync
```

依赖只有 `numpy`、`pillow`、`onnxruntime`；模型权重不随仓库提交，首次运行自动下载。

### 快速开始

```bash
cd script/iconforge

# 交互式爬取 OPPO 榜单（选来源/分类/数量），下载完成后自动生成素材
uv run python 一键爬取并适配.py

# 指定输出目录（默认 /tmp/crawl_out）
uv run python 一键爬取并适配.py -o /tmp/oppo_icons

# 跳过爬取，直接处理已有目录（递归查找 icon.png/jpg/webp/gif）
uv run python 一键爬取并适配.py --adapt-only /tmp/oppo_icons/OPPO

# 生成后把 rec* 素材复制到 my_product/media/theme/uxicons/hdpi/<包名>/
uv run python 一键爬取并适配.py --install

# 处理单个图标
uv run python run.py path/to/icon.png
```

爬虫的落盘结构与仓库一致：

```text
<输出目录>/OPPO/<分类>/<包名>/icon.<png|jpg|webp|gif>
<输出目录>/OPPO/<分类>/<包名>/appinfo.txt   # 软件名 / 包名 / 版本号
```

### 生成的文件

每个应用目录会生成 13 个 PNG：

| 文件                                      | 尺寸              | 说明                                        |
| ----------------------------------------- | ----------------- | ------------------------------------------- |
| `recbg.png` / `recfg.png`                 | 240×240           | ART+ 底板 / 前景                            |
| `recbg_2x2.png` / `recfg_2x2.png`         | 704×704           | 2×2 大图标                                  |
| `recbg_2x1.png` / `recfg_2x1.png`         | 820×240           | 2×1 胶囊                                    |
| `recbg_1x2.png` / `recfg_1x2.png`         | 240×820           | 1×2 胶囊                                    |
| `rec_night.png`                           | 240×240           | 暗色前景（透明底，保留主题色）              |
| `rec_night_2x2.png`                       | 704×704           | 暗色 2×2                                    |
| `rec_night_2x1.png` / `rec_night_1x2.png` | 820×240 / 240×820 | 暗色胶囊                                    |
| `nsd.png`                                 | 240×240           | `#0F0F0F` 底 + 暗色前景（模块未使用，可删） |

`--install` 只复制 `recbg*`、`recfg*`、`rec_night*`，不会复制 `nsd.png`；
它也不会修改 XML，复制后仍需登记 `allApps.xml`（大图标再加 morph 白名单，
`drawableMapping.xml` 由安装/开机脚本自动补齐）：

```bash
python3 script/检查图标适配.py --assets --pkg <包名关键词>
python3 script/生成图标去重清单.py
```

### 显著性模型（IS-Net / BiRefNet / U²-Net）

默认使用 **IS-Net**（1024 输入，约 168MB，Apache-2.0），首次运行自动下载到
`iconforge/assets/`，并用 SHA-256 校验。模型看到的是原始图标（长边最多 1536），
不再先压到 342，细线、文字和浅色描边更完整。

| 别名            | 输入 | 大小   | 许可       | 说明                                                                      |
| --------------- | ---- | ------ | ---------- | ------------------------------------------------------------------------- |
| `isnet`（默认） | 1024 | ~168MB | Apache-2.0 | 纯 CNN，CUDA 单张约 0.1s                                                  |
| `birefnet-lite` | 1024 | ~214MB | MIT        | 边缘更锐利，但含 deform conv，ONNX Runtime 会回退 CPU，单张约 15s，实验性 |
| `u2net`         | 320  | ~168MB | Apache-2.0 | 旧版 U²-Net                                                               |
| `u2netp`        | 320  | 4.6MB  | Apache-2.0 | 轻量回退                                                                  |

```bash
# 切换模型（别名或 ONNX 路径）
uv run python 一键爬取并适配.py --model birefnet-lite
uv run python 一键爬取并适配.py --model /path/to/model.onnx

# 关闭 AI 分割，仅用启发式
uv run python 一键爬取并适配.py --no-saliency
```

- 别名对应的权重缺失时会自动下载（按文件名识别），可用 `ICONFORGE_U2NET_MODEL`
  指定本地文件、`ICONFORGE_U2NET_URL` 覆盖下载地址。
- 下载失败或不需要 AI 分割时自动回退启发式，批量不会中断。
- 想定位抠图问题可加 `--debug-mask`，会在应用目录额外输出
  `debug_mask.png`（显著性热区 + alpha 轮廓），不计入 13 个正式文件。

### 模型 A/B 评测

```bash
bash gpu.sh 评测.py --apps /tmp/oppo_icons/OPPO --limit 50 \
    --models isnet,birefnet-lite,u2net
```

结果输出到 `crawl_out_eval/report.html`（缩略图 + 覆盖率/底部残留/边缘密度等指标），
不会改动正式素材。

### 用 GPU 加速（可选）

GPU 使用独立的 `onnxruntime-gpu` 环境；`uv sync` / `uv run` 会按 `uv.lock` 恢复
CPU 版，因此启用 GPU 后请改用 `bash gpu.sh` 运行：

```bash
cd script/iconforge
uv pip uninstall onnxruntime onnxruntime-gpu
uv pip install "onnxruntime-gpu==1.32.0" --index-url https://mirrors.aliyun.com/pypi/simple/
uv pip install nvidia-cudnn-cu13 nvidia-cuda-runtime nvidia-curand \
    --index-url https://mirrors.aliyun.com/pypi/simple/

bash gpu.sh -c "import onnxruntime as o; print(o.get_available_providers())"
bash gpu.sh 一键爬取并适配.py --adapt-only /tmp/crawl_out/OPPO
```

- 出现 `CUDAExecutionProvider` 即生效；初始化失败会自动回退 CPU。
- WSL 下 Windows 驱动只提供 `libcuda`，CUDA 13 / cuDNN 9 运行库由上面的 pip 包提供，
  `gpu.sh` 会把 `site-packages/nvidia/*/lib` 加入 `LD_LIBRARY_PATH`。
- 没有 N 卡时继续用 `uv run`，保持 CPU 推理。

### 并行处理

默认 `--jobs 0` 自动并行：检测到 CUDA 时启动 3 个进程（每个约 400MB 显存），
纯 CPU 时最多 8 个。进程池会各自加载一次模型，适合成百上千个图标的批量处理。

```bash
# 显式指定进程数
uv run python 一键爬取并适配.py --jobs 6 --adapt-only /tmp/oppo_icons
```

- 5000 级图标实测：顺序约 45 分钟，3 进程约 15–25 分钟；
- 单张图标想保持顺序处理，用 `--jobs 1`；
- GPU 显存紧张时降低 `--jobs`（实测 4 路接近 6GB 上限且不再提速）。

### 常用参数

| 参数                  | 作用                                                   |
| --------------------- | ------------------------------------------------------ |
| `-o, --output`        | 爬取输出目录                                           |
| `--adapt-only DIR...` | 跳过爬取，处理已有目录                                 |
| `--install`           | 复制素材到模块图标目录                                 |
| `--no-saliency`       | 关闭显著性模型，仅用启发式                             |
| `--model`             | 模型别名 isnet/birefnet-lite/u2net/u2netp 或 ONNX 路径 |
| `--jobs`              | 并行进程数，0=自动（GPU 默认 3，CPU 最多 8）           |
| `--debug-mask`        | 额外输出 debug_mask.png 供排查                         |
| `--dry-run`           | 只分析，不写文件                                       |
| `--quiet`             | 只输出错误                                             |

### 许可

- IS-Net / DIS：Apache-2.0
- BiRefNet：MIT
- U²-Net 权重与网络结构：Apache-2.0
- ONNX Runtime：MIT

详见 [iconforge/NOTICE](iconforge/NOTICE)。榜单接口与签名协议参考
[AppMarket](https://gitlab.com/FengGuan/AppMarket)。
