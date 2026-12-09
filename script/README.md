# script 目录

日常操作统一收进本地管理面板，不再直接运行零散脚本：

```bash
python3 script/管理面板.py
# 浏览器打开 http://127.0.0.1:8780
```

面板包含：采集与生成、审核、检查、去重、删除、打包、推送、评测。
长任务在后台运行，可看日志、可取消；同一时间只跑一个任务。

## 目录结构

```text
script/
├── 管理面板.py                  # 面板启动器
├── 打包成magisk模块.py          # CI 入口（薄包装，逻辑在 panel/core/pack.py）
├── panel/
│   ├── server.py               # HTTP 路由、静态页、审核页合并
│   ├── jobs.py                 # 单任务运行器（子进程 + 日志 + 取消）
│   ├── actions.py             # 动作/表单/参数校验
│   ├── runner.py              # 子进程入口：python -m panel.runner
│   ├── review.py              # 审核页适配
│   ├── core/                  # 原脚本逻辑
│   │   ├── crawl.py           # OPPO 榜单爬虫
│   │   ├── adapt.py           # 爬取 → 生成素材
│   │   ├── pack.py            # 模块打包
│   │   ├── check.py           # 检查 XML/素材登记
│   │   ├── dedupe.py          # 去重清单
│   │   ├── remove.py          # 删除适配
│   │   ├── push.py            # 打包 + adb 推送
│   │   ├── eval.py            # 模型 A/B 评测
│   │   └── review_core.py     # 审核页逻辑
│   └── ui/                    # index.html / app.js / style.css
├── iconforge/                 # 图标素材生成工程（Python 包）
├── LabelDump.java             # labels.dex 源码：解析应用名
└── README.md
```

`打包成magisk模块.py` 是 GitHub Actions 唯一直接调用的脚本，保留为薄包装；
其余操作都从面板进入。

## 面板操作

| 位置 | 操作 | 对应核心模块 |
| --- | --- | --- |
| 采集与生成 | 爬取榜单并生成素材 | `panel/core/adapt.py` + `crawl.py` |
| 采集与生成 | 只处理已有素材 | `panel/core/adapt.py` |
| 采集与生成 | 处理单个图标 | `iconforge.cli` |
| 审核 | 图标审核（内嵌页面） | `panel/core/review_core.py` |
| 维护 | 检查图标适配 | `panel/core/check.py` |
| 维护 | 生成去重清单 | `panel/core/dedupe.py` |
| 维护 | 删除图标适配 | `panel/core/remove.py` |
| 构建 | 打包模块 | `panel/core/pack.py` |
| 构建 | 打包并推送到手机 | `panel/core/push.py` |
| 评测 | 模型评测 | `panel/core/eval.py` |

面板默认只监听 `127.0.0.1:8780`；需要从其他机器访问时加 `--host 0.0.0.0`。

## iconforge：图标素材生成

### 环境准备

需要 Python ≥ 3.10 和 [uv](https://github.com/astral-sh/uv)：

```bash
cd script/iconforge
uv sync
```

依赖只有 `numpy`、`pillow`、`onnxruntime`；模型权重不随仓库提交，首次运行自动下载。

### 落盘结构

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
也不会修改 XML，复制后仍需在面板「维护 → 检查图标适配」登记
（大图标再加 morph 白名单，`drawableMapping.xml` 由安装/开机脚本自动补齐）。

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

- 别名对应的权重缺失时会自动下载（按文件名识别），可用 `ICONFORGE_U2NET_MODEL`
  指定本地文件、`ICONFORGE_U2NET_URL` 覆盖下载地址。
- 下载失败或不需要 AI 分割时自动回退启发式，批量不会中断。
- 想定位抠图问题可勾选「输出调试蒙版」，会在应用目录额外输出
  `debug_mask.png`（显著性热区 + alpha 轮廓），不计入 13 个正式文件。

### 模型 A/B 评测

面板「评测 → 模型评测」选择素材目录与模型，结果输出到
`iconforge/crawl_out_eval/report.html`（缩略图 + 覆盖率/底部残留/边缘密度等指标），
不会改动正式素材。面板里可直接点「打开评测报告」。

### 用 GPU 加速（可选）

GPU 使用独立的 `onnxruntime-gpu` 环境；`uv sync` / `uv run` 会按 `uv.lock` 恢复
CPU 版，因此启用 GPU 后请改用 `bash gpu.sh`。面板里的「使用 GPU」默认已勾选，
没有 CUDA 或未装 `onnxruntime-gpu` 时会自动回退 CPU。已有 `.venv` 时面板直接复用
该环境，不会触发 `uv sync` 覆盖 GPU 包：

```bash
cd script/iconforge
uv pip uninstall onnxruntime onnxruntime-gpu
uv pip install "onnxruntime-gpu==1.32.0" --index-url https://mirrors.aliyun.com/pypi/simple/
uv pip install nvidia-cudnn-cu13 nvidia-cuda-runtime nvidia-curand \
    --index-url https://mirrors.aliyun.com/pypi/simple/

bash gpu.sh -c "import onnxruntime as o; print(o.get_available_providers())"
```

- 出现 `CUDAExecutionProvider` 即生效；初始化失败会自动回退 CPU。
- 新克隆的仓库第一次用 GPU 时不会自动安装 GPU 包：缺少 `.venv` 会先用 `uv`
  装基础依赖（CPU），并在任务日志里打印上面的配置命令；已有环境但没装
  `onnxruntime-gpu` 时同样会提示并回退 CPU，不会中断任务。
- WSL 下 Windows 驱动只提供 `libcuda`，CUDA 13 / cuDNN 9 运行库由上面的 pip 包提供，
  `gpu.sh` 会把 `site-packages/nvidia/*/lib` 加入 `LD_LIBRARY_PATH`。
- 没有 N 卡时继续用 CPU，保持默认即可。

### 并行处理

默认自动并行：检测到 CUDA 时启动 3 个进程（每个约 400MB 显存），
纯 CPU 时最多 8 个。进程池会各自加载一次模型，适合成百上千个图标的批量处理。

- 5000 级图标实测：顺序约 45 分钟，3 进程约 15–25 分钟；
- 单张图标想保持顺序处理，把并行数设为 1；
- GPU 显存紧张时降低并行数（实测 4 路接近 6GB 上限且不再提速）。

## 命令行调试

面板是日常入口；CI 与调试仍可直接调用核心模块：

```bash
# CI：打包模块（GitHub Actions 使用同一入口）
python3 script/打包成magisk模块.py -q --split ...

# 基础维护（stdlib）
cd script
python3 -m panel.core.check --assets --pkg <包名关键词>
python3 -m panel.core.dedupe --dry-run
python3 -m panel.core.remove <包名> --dry-run

# iconforge 相关（使用 iconforge 的 uv 环境）
PYTHONPATH=$PWD uv run --project iconforge python -m panel.core.adapt --adapt-only /tmp/crawl_out/OPPO
```

## 许可

- IS-Net / DIS：Apache-2.0
- BiRefNet：MIT
- U²-Net 权重与网络结构：Apache-2.0
- ONNX Runtime：MIT

详见 [iconforge/NOTICE](iconforge/NOTICE)。榜单接口与签名协议参考
[AppMarket](https://gitlab.com/FengGuan/AppMarket)。
