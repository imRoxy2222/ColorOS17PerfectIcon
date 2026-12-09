#!/usr/bin/env python3
"""ColorOS 完美图标 Magisk 模块打包脚本。

Linux / macOS / Windows 通用，自动识别当前系统（其实只需要 Python 3）。
脚本会自动跳过 code/、doc/、script/、.git/ 等无关内容，在 dist/ 下生成可直接刷入的
Magisk 模块 zip。

用法：
    python3 script/打包成magisk模块.py             # 输出 dist/<id>-<commit数>.zip
    python3 script/打包成magisk模块.py -o out.zip  # 指定输出路径
    python3 script/打包成magisk模块.py -q          # 静默模式

    # KernelSU Modules 要求 release 里的模块 zip 不超过 100 MiB：
    # --split 把图标归档放到模块 zip 外（安装时下载），模块 zip 只保留脚本与清单。
    python3 script/打包成magisk模块.py --split --payload icons.bin --tag 9 -o out.zip

Windows 上如果 python 不在 PATH，可尝试 `py script/打包成magisk模块.py`。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 图标源目录：打包时不再散放这上万个文件，而是压成一个不压缩的内部归档，
# 安装脚本再按本机已安装的包名按需解出，避免刷写时逐个小文件写入。
ICON_ROOT = ROOT / "my_product" / "media" / "theme" / "uxicons" / "hdpi"
ICON_ARCHIVE_NAME = "icons.zip"

# 异形图标（1x2/2x1/2x2 大图标）单独归档，安装时由用户决定是否下载
MORPH_ARCHIVE_NAME = "icons-morph.zip"
MORPH_DEDUPE_LIST = "morph_dedupe.list"
MORPH_SUFFIXES = ("_1x2", "_2x1", "_2x2")
MORPH_WHITELIST = "morph_icons_whitelist.xml"

# 图标归档外置时，安装脚本从这里下载；tag 为空则使用 latest
RELEASE_BASE = "https://github.com/imRoxy2222/ColorOS17PerfectIcon/releases"

# 整个目录跳过（按目录名，任意层级匹配）
EXCLUDE_DIRS = {
    ".git", ".idea", ".vscode", ".trae", "__pycache__",
    "code", "doc", "dist", "script", "build",
}

# 指定文件名跳过
EXCLUDE_FILES = {
    ".gitignore", ".DS_Store", "Thumbs.db", "desktop.ini", "打包成magisk模块.py", "README.md",
    "module.yaml", "update.json", "icon-pack.conf",
}

# 按扩展名跳过；uxicons.zip 例外（uninstall.sh 需要它）
EXCLUDE_SUFFIXES = {".zip", ".apk", ".pyc", ".pyo", ".log", ".swp"}
KEEP_ZIP = "uxicons.zip"

# 需要保留可执行权限的文件
EXECUTABLE_FILES = {
    "customize.sh", "post-fs-data.sh", "uninstall.sh", "service.sh",
    "icon_sync.sh", "action.sh", "webui.sh", "update-binary",
}

# 打包前必须存在的文件
REQUIRED_FILES = [
    "module.prop",
    "customize.sh",
    "META-INF/com/google/android/update-binary",
    "META-INF/com/google/android/updater-script",
]

# 隐藏文件默认跳过，但这些必须保留
KEEP_HIDDEN = {".nomedia"}


def parse_prop(path: Path) -> dict[str, str]:
    """读取 Magisk module.prop 的 key=value。"""
    props: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        props[key.strip()] = value.strip()
    return props


def git_commit_count() -> int | None:
    """当前 HEAD 的 commit 数；不在 git 仓库时返回 None。"""
    try:
        result = subprocess.run(
            ["git", "rev-list", "--count", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode != 0:
            return None
        return int(result.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def apply_commit_version(data: bytes, count: int) -> bytes:
    """把 module.prop 里的 version / versionCode 改写成 commit 数。"""
    lines = []
    for line in data.decode("utf-8").splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in ("version", "versionCode"):
            line = f"{key}={count}"
        lines.append(line)
    return ("\n".join(lines) + "\n").encode("utf-8")


def sha256_file(path: Path) -> str:
    """计算文件 sha256，避免把大文件一次性读进内存。"""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_payload_conf(
    asset_name: str,
    digest: str,
    tag: str | None,
    morph_asset: str | None = None,
    morph_digest: str | None = None,
    version: int | None = None,
    meta_asset: str | None = None,
    meta_digest: str | None = None,
) -> bytes:
    """生成安装脚本读取的图标下载地址与校验值。

    version 为图标包版本（commit 数），供 WebUI 判断是否有更新；
    meta 是清单/去重素材包，只有图标包预发布才会提供。
    """
    def url_of(name: str) -> str:
        if tag:
            return f"{RELEASE_BASE}/download/{tag}/{name}"
        return f"{RELEASE_BASE}/latest/download/{name}"

    lines = [f"ICONS_URL={url_of(asset_name)}", f"ICONS_SHA256={digest}"]
    if version is not None:
        lines.append(f"ICONS_VER={version}")
    if morph_asset and morph_digest:
        lines += [f"MORPH_URL={url_of(morph_asset)}", f"MORPH_SHA256={morph_digest}"]
        if version is not None:
            lines.append(f"MORPH_VER={version}")
    if meta_asset and meta_digest:
        lines += [f"META_URL={url_of(meta_asset)}", f"META_SHA256={meta_digest}"]
    return ("\n".join(lines) + "\n").encode("utf-8")


def is_morph(rel: Path) -> bool:
    """异形素材判定：尺寸后缀，外加变形白名单本身。"""
    if rel.as_posix() == MORPH_WHITELIST:
        return True
    return rel.stem.endswith(MORPH_SUFFIXES)


def partition_dedupe(text: str) -> tuple[bytes, bytes]:
    """把 dedupe.list 按异形/非异形拆成两份，安装时分别补回。"""
    base: list[str] = []
    morph: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        rel = Path(stripped.split()[0])
        (morph if is_morph(rel) else base).append(stripped)

    def dump(items: list[str]) -> bytes:
        return ("".join(f"{item}\n" for item in items)).encode("utf-8")

    return dump(base), dump(morph)


def _manifest_icon_paths() -> set[str]:
    """去重/暗色补回清单里的文件在运行时会出现，生成索引时按“存在”处理。"""
    paths: set[str] = set()
    dedupe = ROOT / "dedupe.list"
    if dedupe.is_file():
        for line in dedupe.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if stripped:
                paths.add(stripped.split()[0])
    night = ROOT / "my_product" / "media" / "theme" / "uxicons" / "night_fill.list"
    if night.is_file():
        for line in night.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if stripped:
                paths.add(stripped)
    return paths


def build_adapted_index() -> tuple[bytes, dict[str, int]]:
    """生成 WebUI 用的适配索引：目录名 + 亮色/暗色/异形标记。"""
    if not ICON_ROOT.is_dir():
        return b"[]", {"total": 0, "light": 0, "dark": 0, "morph": 0}

    present = {
        path.relative_to(ICON_ROOT).as_posix()
        for path in ICON_ROOT.rglob("*")
        if path.is_file()
    }
    present.update(_manifest_icon_paths())

    def usable(name: str) -> bool:
        if name.startswith((".", "temp_", "plus.", "icons-")) or name.endswith(".bak"):
            return False
        return "." in name

    by_dir: dict[str, list[str]] = {
        child.name: [] for child in ICON_ROOT.iterdir() if child.is_dir() and usable(child.name)
    }
    for rel in present:
        head, _, _ = rel.partition("/")
        bucket = by_dir.get(head)
        if bucket is not None:
            bucket.append(rel)

    entries: list[dict[str, object]] = []
    stats = {"total": 0, "light": 0, "dark": 0, "morph": 0}
    for name in sorted(by_dir):
        files = by_dir[name]
        light = f"{name}/recfg.png" in files
        dark = f"{name}/rec_night.png" in files
        morph = any(is_morph(Path(rel)) for rel in files)
        entries.append({"k": name, "l": int(light), "d": int(dark), "m": int(morph)})
        stats["total"] += 1
        stats["light"] += int(light)
        stats["dark"] += int(dark)
        stats["morph"] += int(morph)

    data = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return data, stats


def iter_files(exclude_paths: set[Path]):
    """按稳定顺序遍历需要打包的文件。"""
    for dirpath, dirnames, filenames in os.walk(ROOT):
        current = Path(dirpath)
        # 图标目录单独打包成 icons.zip，不逐个写入模块 zip
        if current == ICON_ROOT or ICON_ROOT in current.parents:
            continue
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in EXCLUDE_DIRS and not d.startswith(".")
        )
        for name in sorted(filenames):
            path = current / name
            if path.resolve() in exclude_paths:
                continue
            if name in EXCLUDE_FILES:
                continue
            if name.startswith(".") and name not in KEEP_HIDDEN:
                continue
            if path.suffix.lower() in EXCLUDE_SUFFIXES and name != KEEP_ZIP:
                continue
            yield path, path.relative_to(ROOT)


def collect_icon_files() -> list[Path]:
    """hdpi 下的全部图标文件（按路径排序，保证产物稳定）。"""
    if not ICON_ROOT.is_dir():
        return []
    return sorted(p for p in ICON_ROOT.rglob("*") if p.is_file())


def write_icon_archive(dest: Path, icon_files: list[Path]) -> None:
    """把图标打成一个不压缩的 zip：安装时可按包名随机寻址，只读需要的条目。"""
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_STORED) as zf:
        for path in icon_files:
            info = zipfile.ZipInfo(path.relative_to(ICON_ROOT).as_posix())
            info.compress_type = zipfile.ZIP_STORED
            info.date_time = time.localtime(path.stat().st_mtime)[:6]
            info.external_attr = (0o100000 | 0o644) << 16
            zf.writestr(info, path.read_bytes())


# WebUI 更新图标包时必须一并更新的清单/去重素材（路径相对模块根目录）
META_FIXED_FILES = (
    "removed.list",
    "my_product/media/theme/uxicons/night_fill.list",
)


def write_meta_archive(dest: Path, base_dedupe: bytes, morph_dedupe: bytes) -> None:
    """把去重清单、blob 与暗色清单打成一个不压缩 zip，供 WebUI 单独更新。"""
    entries: list[tuple[str, bytes]] = [("dedupe.list", base_dedupe)]
    if morph_dedupe:
        entries.append(("morph_dedupe.list", morph_dedupe))
    for rel in META_FIXED_FILES:
        path = ROOT / rel
        if path.is_file():
            entries.append((rel, path.read_bytes()))
    blob_root = ROOT / "dedupe_blobs"
    if blob_root.is_dir():
        for path in sorted(blob_root.rglob("*")):
            if path.is_file():
                entries.append((path.relative_to(ROOT).as_posix(), path.read_bytes()))

    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_STORED) as zf:
        for arcname, data in entries:
            info = zipfile.ZipInfo(arcname)
            info.compress_type = zipfile.ZIP_STORED
            info.date_time = time.localtime()[:6]
            info.external_attr = (0o100000 | 0o644) << 16
            zf.writestr(info, data)


def clean_dist(output: Path) -> int:
    """删除 dist 中除本次输出外的旧产物，返回删除数量。"""
    dist = ROOT / "dist"
    if not dist.is_dir():
        return 0
    removed = 0
    for entry in dist.iterdir():
        if entry.resolve() == output:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
        removed += 1
    return removed


def build(
    output: Path,
    quiet: bool = False,
    split: bool = False,
    payload: Path | None = None,
    morph_payload: Path | None = None,
    meta_payload: Path | None = None,
    conf_out: Path | None = None,
    tag: str | None = None,
) -> Path:
    missing = [f for f in REQUIRED_FILES if not (ROOT / f).is_file()]
    if missing:
        raise SystemExit("缺少必要文件：" + ", ".join(missing))

    props = parse_prop(ROOT / "module.prop")
    module_id = props.get("id", "module")
    version = props.get("version", "unknown")
    commit_count = git_commit_count()

    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    if payload is None:
        built_version = commit_count if commit_count is not None else version
        payload = output.parent / f"{module_id}-{built_version}-icons.bin"
    else:
        payload = payload.resolve()
    if morph_payload is None:
        morph_payload = payload.parent / f"{module_id}-morph{payload.suffix}"
    else:
        morph_payload = morph_payload.resolve()
    if meta_payload is not None:
        meta_payload = meta_payload.resolve()
    if conf_out is not None:
        conf_out = conf_out.resolve()

    removed = clean_dist(output)
    if output.exists():
        output.unlink()
    exclude_paths = {output, ROOT / Path(__file__).name, payload, morph_payload}
    if meta_payload is not None:
        exclude_paths.add(meta_payload)
    if conf_out is not None:
        exclude_paths.add(conf_out)

    files = list(iter_files(exclude_paths))
    icon_files = collect_icon_files()
    base_icons = [p for p in icon_files if not is_morph(p.relative_to(ICON_ROOT))]
    morph_icons = [p for p in icon_files if is_morph(p.relative_to(ICON_ROOT))]
    adapted_data, adapted_stats = build_adapted_index()
    total_size = 0
    icon_archive_size = 0
    morph_archive_size = 0

    # 图标包预发布用的清单归档：dedupe.list 与模块 zip 一样按异形/非异形分流
    dedupe_src = ROOT / "dedupe.list"
    base_dedupe = dedupe_src.read_bytes() if dedupe_src.is_file() else b""
    morph_dedupe = b""
    if morph_icons and base_dedupe:
        base_dedupe, morph_dedupe = partition_dedupe(base_dedupe.decode("utf-8"))

    meta_digest: str | None = None
    if split and base_icons and meta_payload is not None:
        meta_payload.parent.mkdir(parents=True, exist_ok=True)
        write_meta_archive(meta_payload, base_dedupe, morph_dedupe)
        meta_digest = sha256_file(meta_payload)

    with tempfile.TemporaryDirectory(dir=output.parent) as tmpdir:
        icon_archive = Path(tmpdir) / ICON_ARCHIVE_NAME
        write_icon_archive(icon_archive, base_icons)
        icon_archive_size = icon_archive.stat().st_size

        morph_archive = Path(tmpdir) / MORPH_ARCHIVE_NAME
        if morph_icons:
            write_icon_archive(morph_archive, morph_icons)
            morph_archive_size = morph_archive.stat().st_size

        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            # 没有入模的额外条目（异形去重清单在 dedupe.list 分流后补写）
            pending: list[tuple[str, bytes]] = []

            for path, rel in files:
                data = path.read_bytes()
                arcname = rel.as_posix()
                if arcname == "module.prop" and commit_count is not None:
                    data = apply_commit_version(data, commit_count)

                # 去重清单按异形/非异形分流，异形包没装时不会被补回
                if arcname == "dedupe.list" and morph_icons:
                    base_list, morph_list = partition_dedupe(data.decode("utf-8"))
                    data = base_list
                    if morph_list:
                        pending.append((MORPH_DEDUPE_LIST, morph_list))

                total_size += len(data)

                info = zipfile.ZipInfo(arcname)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.date_time = time.localtime(path.stat().st_mtime)[:6]
                mode = 0o755 if path.name in EXECUTABLE_FILES else 0o644
                info.external_attr = (0o100000 | mode) << 16  # 保留 Unix 权限位
                zf.writestr(info, data, compresslevel=9)

                if not quiet:
                    print(f"  + {arcname}")

            for name, data in pending:
                info = zipfile.ZipInfo(name)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.date_time = time.localtime()[:6]
                info.external_attr = (0o100000 | 0o644) << 16
                zf.writestr(info, data, compresslevel=9)
                total_size += len(data)
                if not quiet:
                    print(f"  + {name}（异形去重清单）")

            # WebUI 适配索引：只进构建产物，避免与素材不同步
            info = zipfile.ZipInfo("webroot/adapted.json")
            info.compress_type = zipfile.ZIP_DEFLATED
            info.date_time = time.localtime()[:6]
            info.external_attr = (0o100000 | 0o644) << 16
            zf.writestr(info, adapted_data, compresslevel=9)
            total_size += len(adapted_data)
            if not quiet:
                print(f"  + webroot/adapted.json（{adapted_stats['total']} 条适配索引）")

            if base_icons and split:
                # 模块 zip 不内嵌图标，只写入下载地址与校验值
                conf = build_payload_conf(
                    payload.name,
                    sha256_file(icon_archive),
                    tag,
                    morph_payload.name if morph_icons else None,
                    sha256_file(morph_archive) if morph_icons else None,
                    version=commit_count,
                    meta_asset=meta_payload.name if (meta_payload is not None and meta_digest) else None,
                    meta_digest=meta_digest,
                )
                info = zipfile.ZipInfo("payload.conf")
                info.compress_type = zipfile.ZIP_DEFLATED
                info.date_time = time.localtime()[:6]
                info.external_attr = (0o100000 | 0o644) << 16
                zf.writestr(info, conf, compresslevel=9)
                total_size += len(conf)
                if not quiet:
                    print("  + payload.conf（图标下载地址）")
                if conf_out is not None:
                    conf_out.parent.mkdir(parents=True, exist_ok=True)
                    conf_out.write_bytes(conf)
                    if not quiet:
                        print(f"  + {conf_out}（图标包清单副本）")
            else:
                # 内部归档已是不压缩数据，外层也用 STORE，避免白耗 CPU 和解压时间
                if base_icons:
                    zf.write(icon_archive, arcname=ICON_ARCHIVE_NAME, compress_type=zipfile.ZIP_STORED)
                    total_size += icon_archive_size
                    if not quiet:
                        print(f"  + {ICON_ARCHIVE_NAME}（{len(base_icons)} 个图标文件）")
                if morph_icons:
                    zf.write(morph_archive, arcname=MORPH_ARCHIVE_NAME, compress_type=zipfile.ZIP_STORED)
                    total_size += morph_archive_size
                    if not quiet:
                        print(f"  + {MORPH_ARCHIVE_NAME}（{len(morph_icons)} 个异形图标文件）")

        if base_icons and split:
            payload.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(icon_archive, payload)
            if morph_icons:
                morph_payload.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(morph_archive, morph_payload)

    if not quiet:
        excluded = sorted(EXCLUDE_DIRS & {p.name for p in ROOT.iterdir() if p.is_dir()})
        print()
        print(f"系统      : {sys.platform}")
        print(f"模块      : {module_id} {commit_count if commit_count is not None else version}")
        print(f"文件数量  : {len(files)}（另有 {len(base_icons)} 个图标、{len(morph_icons)} 个异形图标）")
        print(
            f"WebUI 索引: {adapted_stats['total']} 条"
            f"（亮 {adapted_stats['light']} / 暗 {adapted_stats['dark']} / 异形 {adapted_stats['morph']}，"
            f"{len(adapted_data) / 1024:.0f} KB）"
        )
        print(f"原始大小  : {total_size / 1024 / 1024:.2f} MiB")
        print(f"压缩后    : {output.stat().st_size / 1024 / 1024:.2f} MiB")
        print(f"输出      : {output}")
        if split and base_icons:
            print(f"图标归档  : {payload}（{icon_archive_size / 1024 / 1024:.2f} MiB，安装时下载）")
            if morph_icons:
                print(f"异形归档  : {morph_payload}（{morph_archive_size / 1024 / 1024:.2f} MiB，安装时可选下载）")
            if meta_payload is not None and meta_digest:
                meta_size = meta_payload.stat().st_size
                print(f"清单归档  : {meta_payload}（{meta_size / 1024 / 1024:.2f} MiB，WebUI 更新用）")
            if conf_out is not None:
                print(f"图标清单  : {conf_out}")
        elif base_icons:
            print(f"图标归档  : {ICON_ARCHIVE_NAME}（内置）")
            if morph_icons:
                print(f"异形归档  : {MORPH_ARCHIVE_NAME}（内置）")
        if removed:
            print(f"已清理 dist: {removed} 项旧产物")
        if excluded:
            print(f"已排除目录: {', '.join(excluded)}")

    return output


def main() -> None:
    # Windows 控制台默认 GBK，避免中文输出报错
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="打包 ColorOS 完美图标 Magisk 模块")
    parser.add_argument("-o", "--output", help="输出 zip 路径（默认 dist/<id>-<commit数>.zip）")
    parser.add_argument("-q", "--quiet", action="store_true", help="不打印文件清单")
    parser.add_argument(
        "--split",
        action="store_true",
        help="图标归档放到模块 zip 外，安装时按 payload.conf 下载（用于 KernelSU Modules 100 MiB 限制）",
    )
    parser.add_argument("--payload", help="--split 时图标归档的输出路径（默认与模块 zip 同目录）")
    parser.add_argument(
        "--morph-payload",
        help="--split 时异形图标归档的输出路径（默认 <模块id>-morph<后缀>，与主归档同目录）",
    )
    parser.add_argument(
        "--meta-payload",
        help="--split 时清单/去重素材归档的输出路径（WebUI 更新图标包时使用）",
    )
    parser.add_argument("--conf-out", help="额外输出一份 payload.conf 副本（图标包发布用）")
    parser.add_argument("--tag", help="Release tag，用于拼出图标下载地址；缺省使用 releases/latest")
    args = parser.parse_args()

    if args.output:
        output = Path(args.output)
    else:
        props = parse_prop(ROOT / "module.prop")
        commit_count = git_commit_count()
        version = commit_count if commit_count is not None else props.get("version", "unknown")
        name = f"{props.get('id', 'module')}-{version}.zip"
        output = ROOT / "dist" / name

    payload = Path(args.payload) if args.payload else None
    morph_payload = Path(args.morph_payload) if args.morph_payload else None
    meta_payload = Path(args.meta_payload) if args.meta_payload else None
    conf_out = Path(args.conf_out) if args.conf_out else None
    build(
        output,
        quiet=args.quiet,
        split=args.split,
        payload=payload,
        morph_payload=morph_payload,
        meta_payload=meta_payload,
        conf_out=conf_out,
        tag=args.tag,
    )


if __name__ == "__main__":
    main()
