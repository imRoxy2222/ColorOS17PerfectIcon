"""动作定义：表单字段、参数校验、子进程启动方式。

面板和 runner 共用这里的 ACTIONS；新增操作通常只需要加一条动作。
"""

from __future__ import annotations

import json
import os
import shutil
import sys

from . import BASE, ICONFORGE

GROUPS = ["采集与生成", "审核", "维护", "构建", "评测"]
MODEL_LABELS = {
    "isnet": "isnet（默认，综合效果最好，速度较快）",
    "birefnet-lite": "birefnet-lite（边缘最锐利，速度很慢，实验性）",
    "u2net": "u2net（旧版，效果一般）",
    "u2netp": "u2netp（轻量快速，效果一般）",
}
MODELS = list(MODEL_LABELS)


def _f(key, label, ftype="text", default=None, options=None, placeholder="", help="", **extra):
    field = {"key": key, "label": label, "type": ftype}
    if default is not None:
        field["default"] = default
    if options is not None:
        field["options"] = options
    if placeholder:
        field["placeholder"] = placeholder
    if help:
        field["help"] = help
    field.update(extra)
    return field


def _s(value, default=""):
    return str(value if value is not None else default).strip()


def _i(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _lines(value):
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [line.strip() for line in str(value or "").splitlines() if line.strip()]


def _append_flags(argv, values, flags):
    for key, flag in flags:
        if values.get(key):
            argv.append(flag)


def _build_crawl(values):
    output = _s(values.get("output"), "/tmp/crawl_out")
    category = _s(values.get("category"), "全部") or "全部"
    count = _i(values.get("count"), 20)
    if count <= 0:
        raise ValueError("每个分类数量必须大于 0")
    jobs = _i(values.get("jobs"), 0)
    if jobs < 0:
        raise ValueError("并行数不能为负")
    argv = [
        "-o", output,
        "--source", "OPPO",
        "--category", category,
        "--count", str(count),
        "--model", _s(values.get("model"), "isnet"),
        "--jobs", str(jobs),
    ]
    _append_flags(argv, values, (
        ("install", "--install"),
        ("no_saliency", "--no-saliency"),
        ("debug_mask", "--debug-mask"),
        ("dry_run", "--dry-run"),
    ))
    return argv


def _build_adapt(values):
    dirs = _lines(values.get("dirs"))
    if not dirs:
        raise ValueError("请填写至少一个素材目录")
    jobs = _i(values.get("jobs"), 0)
    if jobs < 0:
        raise ValueError("并行数不能为负")
    argv = [
        "--adapt-only", *dirs,
        "--model", _s(values.get("model"), "isnet"),
        "--jobs", str(jobs),
    ]
    _append_flags(argv, values, (
        ("install", "--install"),
        ("no_saliency", "--no-saliency"),
        ("debug_mask", "--debug-mask"),
        ("dry_run", "--dry-run"),
    ))
    return argv


def _build_run_single(values):
    path = _s(values.get("path"))
    if not path:
        raise ValueError("请填写图标或目录路径")
    argv = [path, "--model", _s(values.get("model"), "isnet"), "--jobs", str(_i(values.get("jobs"), 0))]
    _append_flags(argv, values, (
        ("no_saliency", "--no-saliency"),
        ("debug_mask", "--debug-mask"),
        ("dry_run", "--dry-run"),
    ))
    return argv


def _build_check(values):
    argv = []
    pkg = _s(values.get("pkg"))
    if pkg:
        argv += ["--pkg", pkg]
    _append_flags(argv, values, (
        ("assets", "--assets"),
        ("strict", "--strict"),
        ("verbose", "-v"),
    ))
    return argv


def _build_dedupe(values):
    return ["--dry-run"] if values.get("dry_run") else []


def _build_remove(values):
    target = _s(values.get("target"))
    if not target or "/" in target or "\\" in target or ".." in target:
        raise ValueError("目标名称不合法")
    argv = [target]
    _append_flags(argv, values, (
        ("dry_run", "--dry-run"),
        ("force_merged", "--force-merged"),
    ))
    return argv


def _build_pack(values):
    argv = []
    output = _s(values.get("output"))
    if output:
        argv += ["-o", output]
    if values.get("quiet"):
        argv.append("-q")
    if values.get("split"):
        argv.append("--split")
    for key, flag in (
        ("payload", "--payload"),
        ("morph_payload", "--morph-payload"),
        ("meta_payload", "--meta-payload"),
        ("conf_out", "--conf-out"),
        ("tag", "--tag"),
    ):
        value = _s(values.get(key))
        if value:
            argv += [flag, value]
    return argv


def _build_push(values):
    return ["-q"] if values.get("quiet") else []


def _build_eval(values):
    apps = _lines(values.get("apps"))
    if not apps:
        raise ValueError("请填写至少一个素材目录")
    models = _s(values.get("models"))
    if not models:
        raise ValueError("请至少选择一个评测模型")
    limit = _i(values.get("limit"), 0)
    if limit < 0:
        raise ValueError("limit 不能为负")
    return [
        "--apps", *apps,
        "--models", models,
        "--limit", str(limit),
    ]


_COMMON_ICON = [
    _f("model", "模型", "select", "isnet", MODELS, labels=MODEL_LABELS),
    _f("jobs", "并行数（0 = 自动）", "number", 0),
    _f("no_saliency", "关闭显著性裁剪", "checkbox", False,
       help="显著性裁剪用 AI 模型识别图标主体并去掉背景；关闭后改用启发式规则，速度更快，但复杂图标可能抠不干净。"),
    _f("debug_mask", "输出调试蒙版", "checkbox", False,
       help="额外输出 debug_mask.png（显著性热区 + 透明区域轮廓），用于排查抠图问题，不影响正式素材。"),
    _f("dry_run", "只分析不写文件", "checkbox", False),
    _f("gpu", "使用 GPU", "checkbox", True,
       help="默认开启；没有 CUDA 或未装 onnxruntime-gpu 时自动回退 CPU。"),
]

ACTIONS = {
    "crawl_adapt": {
        "id": "crawl_adapt",
        "kind": "job",
        "title": "爬取榜单并生成素材",
        "group": "采集与生成",
        "desc": "从 OPPO 榜单抓取图标，生成 ColorOS 暗色图标素材。",
        "where": "iconforge",
        "module": "panel.core.adapt",
        "arg_main": True,
        "build": _build_crawl,
        "fields": [
            _f("output", "输出目录", "text", "/tmp/crawl_out"),
            _f("category", "分类", "select", "全部", ["全部"],
               options_from="categories",
               help="包含 OPPO 软件分类和「软件热门榜」「游戏热门榜」，默认爬取全部。"),
            _f("count", "每个分类数量", "number", 20),
            *_COMMON_ICON,
            _f("install", "生成后安装到主题目录", "checkbox", False),
        ],
    },
    "adapt_only": {
        "id": "adapt_only",
        "kind": "job",
        "title": "只处理已有素材",
        "group": "采集与生成",
        "desc": "跳过爬取，直接对已有 icon.png 目录生成素材。",
        "where": "iconforge",
        "module": "panel.core.adapt",
        "arg_main": True,
        "build": _build_adapt,
        "fields": [
            _f("dirs", "素材目录（每行一个）", "lines", "", placeholder="/tmp/crawl_out/OPPO/视频播放/com.example.app"),
            *_COMMON_ICON,
            _f("install", "生成后安装到主题目录", "checkbox", False),
        ],
    },
    "run_single": {
        "id": "run_single",
        "kind": "job",
        "title": "处理单个图标",
        "group": "采集与生成",
        "desc": "对单个 icon.png 或目录生成素材。",
        "where": "iconforge",
        "module": "iconforge.cli",
        "arg_main": True,
        "build": _build_run_single,
        "fields": [
            _f("path", "图标/目录路径", "text", "", placeholder="path/to/icon.png"),
            *_COMMON_ICON,
        ],
    },
    "review": {
        "id": "review",
        "kind": "review",
        "title": "图标审核",
        "group": "审核",
        "desc": "逐条预览素材，点击按钮写入仓库并自动提交。",
        "fields": [
            _f("src", "素材目录", "text", "/tmp/crawl_out"),
        ],
    },
    "check_adapt": {
        "id": "check_adapt",
        "kind": "job",
        "title": "检查图标适配",
        "group": "维护",
        "desc": "检查 allApps.xml、暗色清单和三件套是否齐全。",
        "where": "base",
        "module": "panel.core.check",
        "arg_main": False,
        "build": _build_check,
        "fields": [
            _f("pkg", "只检查指定包名", "text", "", placeholder="com.example.app"),
            _f("assets", "检查素材文件", "checkbox", False),
            _f("strict", "严格模式", "checkbox", False),
            _f("verbose", "详细输出", "checkbox", False),
        ],
    },
    "dedupe": {
        "id": "dedupe",
        "kind": "job",
        "title": "生成去重清单",
        "group": "维护",
        "desc": "扫描全库重复图标，刷新 dedupe.list 与 dedupe_blobs。",
        "where": "base",
        "module": "panel.core.dedupe",
        "arg_main": False,
        "build": _build_dedupe,
        "fields": [
            _f("dry_run", "只预览不写入", "checkbox", False),
        ],
    },
    "remove_adapt": {
        "id": "remove_adapt",
        "kind": "job",
        "title": "删除图标适配",
        "group": "维护",
        "desc": "删除指定应用的适配素材和 XML 登记，写入 removed.list。",
        "where": "base",
        "module": "panel.core.remove",
        "arg_main": False,
        "build": _build_remove,
        "danger": True,
        "fields": [
            _f("target", "包名", "text", "", placeholder="com.example.app"),
            _f("dry_run", "只预览不写入", "checkbox", False),
            _f("force_merged", "允许删除合并清单中的条目", "checkbox", False),
        ],
    },
    "pack": {
        "id": "pack",
        "kind": "job",
        "title": "打包模块",
        "group": "构建",
        "desc": "生成 Magisk 模块 zip；拆分构建时可指定外置库路径。",
        "where": "base",
        "module": "panel.core.pack",
        "arg_main": False,
        "build": _build_pack,
        "fields": [
            _f("output", "输出 zip 路径", "text", "", placeholder="留空 = dist/自动命名"),
            _f("split", "拆分主库/异形库", "checkbox", False),
            _f("payload", "主库输出路径", "text", "", placeholder="dist/icons.bin"),
            _f("morph_payload", "异形库输出路径", "text", "", placeholder="dist/icons-morph.bin"),
            _f("meta_payload", "清单包输出路径", "text", "", placeholder="留空 = 不生成"),
            _f("conf_out", "payload.conf 输出路径", "text", "", placeholder="留空 = 默认"),
            _f("tag", "Release tag", "text", "", placeholder="例如 1314"),
            _f("quiet", "安静模式", "checkbox", False),
        ],
    },
    "push": {
        "id": "push",
        "kind": "job",
        "title": "打包并推送到手机",
        "group": "构建",
        "desc": "打包模块后通过分块脚本推送到手机 Download 目录。",
        "where": "base",
        "module": "panel.core.push",
        "arg_main": False,
        "build": _build_push,
        "fields": [
            _f("quiet", "安静模式", "checkbox", False),
        ],
    },
    "eval": {
        "id": "eval",
        "kind": "job",
        "title": "模型评测",
        "group": "评测",
        "desc": "对指定素材目录跑多模型 A/B，产出 report.html。",
        "where": "iconforge",
        "module": "panel.core.eval",
        "arg_main": True,
        "build": _build_eval,
        "fields": [
            _f("apps", "素材目录（每行一个）", "lines", "", placeholder="/tmp/crawl_out/OPPO/视频播放"),
            _f("models", "评测模型", "multi", "isnet,birefnet-lite,u2net", MODELS,
               labels=MODEL_LABELS, help="勾选要对比的模型，isnet 通常综合效果最好。"),
            _f("limit", "每个目录最多几张（0 = 全部）", "number", 0),
            _f("gpu", "使用 GPU", "checkbox", True,
               help="默认开启；没有 CUDA 或未装 onnxruntime-gpu 时自动回退 CPU。"),
        ],
    },
}


def get(action_id):
    return ACTIONS.get(action_id)


def build_argv(action_id, values):
    spec = ACTIONS.get(action_id)
    if not spec or spec.get("kind") == "review":
        raise ValueError("无效动作")
    return spec["build"](values or {})


def runner_command(action_id, values):
    """返回 (cmd, cwd, env)，由 JobRunner 启动 panel.runner。"""
    spec = ACTIONS[action_id]
    payload = json.dumps(values or {}, ensure_ascii=False)
    gpu = bool((values or {}).get("gpu"))
    if spec.get("where") == "iconforge":
        if gpu:
            if shutil.which("bash") is None:
                raise ValueError("未找到 bash，无法使用 GPU 模式")
            cmd = ["bash", "gpu.sh", "-m", "panel.runner", action_id, payload]
        else:
            venv_python = ICONFORGE / ".venv" / "bin" / "python"
            if venv_python.is_file():
                # 直接用现有环境，避免 uv run 按 uv.lock 重装 CPU 版 onnxruntime
                cmd = [str(venv_python), "-m", "panel.runner", action_id, payload]
            else:
                if shutil.which("uv") is None:
                    raise ValueError("未找到 iconforge 环境，请先在 script/iconforge 下执行 uv sync")
                cmd = ["uv", "run", "python", "-m", "panel.runner", action_id, payload]
        cwd = ICONFORGE
    else:
        cmd = [sys.executable, "-m", "panel.runner", action_id, payload]
        cwd = BASE
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BASE) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONUNBUFFERED"] = "1"
    return cmd, cwd, env


def public_schema():
    actions = []
    for spec in ACTIONS.values():
        actions.append({
            key: value
            for key, value in spec.items()
            if key not in ("build", "module", "where", "arg_main")
        })
    return {"groups": GROUPS, "actions": actions}
