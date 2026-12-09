#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""爬取 AppMarket 榜单数据（当前支持 OPPO 软件榜）。

用法:
    python3 crawl_rankings.py                # 默认输出到 /tmp
    python3 crawl_rankings.py -o mydata      # 自定义输出目录

输出结构:
    <输出目录>/<来源>/<类型>/<软件包名>/icon.<ext>
    <输出目录>/<来源>/<类型>/<软件包名>/appinfo.txt
    appinfo.txt 三行依次为: 软件名 / 软件包名 / 版本号

说明: 脚本直接复用 AppMarket 仓库中 OPPO 客户端的签名协议请求官方接口，
      不需要 adb，也不需要手机保持连接。
"""

import argparse
import concurrent.futures
import gzip
import hashlib
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from urllib.parse import quote, urlparse

# ---------------------------------------------------------------------------
# OPPO 客户端常量（与仓库 data/.../remote/oppo/OppoSigner.kt、OppoApi.kt 保持一致）
# ---------------------------------------------------------------------------

HOST = "https://api-cn.store.heytapmobi.com"
ACCEPT = "application/x2-protostuff; charset=UTF-8"
OAK = "cdb09c43063ea6bb"
SECOND_KEY = "09bdc58acb383220be08f4fe8a43775179"
OBSCURE_CODE = (
    "STORENEWMIICeAIBADANBgkqhkiG9w0BAQEFAASCAmIwggJeAgEAAoGBANYFY/UJGSzhIhpx6YM5KJ9yRHc7YeURxzb9tDvJvMfENHlnP3DtVkOIjERbpsSd76fjtZnMWY60TpGLGyrNkvuV40L15JQhHAo9yURpPQoI0eg3SLFmTEI/MUiPRCwfwYf2deqKKlsmMSysYYHX9JiGzQuWiYZaawxprSuiqDGvAgMBAAECgYEAtQ0QV00gGABISljNMy5aeDBBTSBWG2OjxJhxLRbndZM81OsMFysgC7dq+bUS6ke1YrDWgsoFhRxxTtx/2gDYciGp/c/h0Td5pGw7T9W6zo2xWI5oh1WyTnn0Xj17O9CmOk4fFDpJ6bapL+fyDy7gkEUChJ9+p66WSAlsfUhJ2TECQQD5sFWMGE2IiEuz4fIPaDrNSTHeFQQr/ZpZ7VzB2tcG7GyZRx5YORbZmX1jR7l3H4F98MgqCGs88w6FKnCpxDK3AkEA225CphAcfyiH0ShlZxEXBgIYt3V8nQuc/g2KJtiV6eeFkxmOMHbVTPGkARvt5VoPYEjwPTg43oqTDJVtlWagyQJBAOvEeJLno9aHNExvznyD4/pR4hec6qqLNgMyIYMfHCl6d3UodVvC1HO1/nMPl+4GvuRnxuoBtxj/PTe7AlUbYPMCQQDOkf4sVv58tqslO+I6JNyHy3F5RCELtuMUR6rG5x46FLqqwGQbO8ORq+m5IZHTV/Uhr4h6GXNwDQRh1EpVW0gBAkAp/v3tPI1riz6UuG0I6uf5er26yl5evPyPrjrD299L4Qy/1EIunayC7JYcSGlR01+EDYYgwUkec+QgrRC/NstV"
)
SECONDARY_KEYS = (
    "cab2f5d94d4eea71",
    "3e8d4f1ce5aa6e09",
    "c5ca81b0391663db",
    "517e95007dd031cb",
    "f8730121dba1cf23",
)
SECONDARY_SALTS = (
    "d9275c219e852eb5e60cb5ceccd523b5",
    "6bf7d491e5ab9da2931f91eb4c9a1640",
    "0ca3e6b70c4e0fc4cf53ead33d158e83",
    "464c6045b59a38069a3e585d8bfe3b90",
    "f1184b1998cccddd10aa5b8dd039ef8f",
)

# OPPO 设备档案（仓库 oppoPresetProfile 的匿名 realme 配置）
MODEL = "RMX5062"
SDK = "36"
ANDROID_VERSION = "16"
OS_VERSION = "16.0.8.301"
OS_BIG_VERSION = "V16.1.0"

CATEGORY_PATH = "/card/store/v4/cat/app"
CATEGORY_APPS_PATH = "/card/store/v3/cat/resources/alg/1"
RANK_APP_PATH = "/card/store/v3/rank/app"
RANK_GAME_PATH = "/card/store/v3/rank/game"
PAGE_SIZE = 20
MAX_PAGES = 100

SOURCES = ("Xiaomi", "OPPO", "华为", "TapTap", "Google Play", "GitHub")

PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
CATEGORY_CARD = "com.heytap.cdo.card.domain.dto.CategoryCardDto"
PROMO_CARDS = {
    "BannerCardDto",
    "ListBannerCardDto",
    "ListCarouselBannerCardDto",
    "GlobalBannerCardDto",
}

# ---------------------------------------------------------------------------
# 签名
# ---------------------------------------------------------------------------


def _md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _sha1_hex(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _java_url_encode(value: str) -> str:
    """模拟 java.net.URLEncoder.encode(value, "UTF-8")。"""
    out = []
    for byte in value.encode("utf-8"):
        char = chr(byte)
        if char == " ":
            out.append("+")
        elif (char.isalnum() and byte < 0x80) or char in "-.*_":
            out.append(char)
        else:
            out.append("%%%02X" % byte)
    return "".join(out)


class OppoClient:
    def __init__(self) -> None:
        # 匿名实例 ID；与仓库实现一致，仅用于派生稳定的 openId
        self.instance_id = str(uuid.uuid4())

    def _open_id(self) -> str:
        seed = self.instance_id

        def derive(kind: str) -> str:
            return _sha256_hex(f"AppMarket/oppo-open-id/v1/{kind}\0{seed}".encode("utf-8")).lower()

        return f"/{derive('guid')}/{derive('ouid')}/{derive('duid')}"

    @staticmethod
    def _sign(text: str) -> str:
        key = (OAK + SECOND_KEY[18:34] + SECOND_KEY[2:18]).encode("utf-8")
        return _md5_hex(key + text.encode("utf-8") + str(len(text) + 48).encode() + OBSCURE_CODE.encode())

    @staticmethod
    def _secondary_sign(text: str, sign_value: str) -> str:
        first = text + OAK + sign_value
        first_digest = hashlib.md5((first + str(len(first.encode("utf-8")))).encode("utf-8")).digest()
        checksum = sum(abs(byte - 256 if byte > 127 else byte) % 10 for byte in first_digest)
        digit = checksum % 10
        index = digit % len(SECONDARY_KEYS)
        second = text + SECONDARY_KEYS[index] + SECONDARY_SALTS[index]
        material = (second + str(len(second.encode("utf-8")))).encode("utf-8")
        return _md5_hex(material) if digit < 5 else _sha1_hex(material)

    def _headers(self, method: str, path: str, query: str) -> dict:
        timestamp = str(int(time.time() * 1000))
        open_id = self._open_id()
        base = f"realme/{MODEL}/{SDK}/{ANDROID_VERSION}/{OS_BIG_VERSION}/210"
        user_agent = _java_url_encode(f"{base}/4101/122280/12.22.80")
        ocs = _java_url_encode(f"{base}/{MODEL}_{OS_VERSION}(CN01)/122280")
        sign_value = self._sign(ocs + timestamp + open_id + path + query)
        sg_input = (
            _java_url_encode(path + query) + ACCEPT + method.lower() + open_id + timestamp
        ).lower()
        return {
            "Accept": ACCEPT,
            "Content-Type": ACCEPT,
            "User-Agent": user_agent,
            "oak": OAK,
            "id": open_id,
            "ocs": ocs,
            "appid": "realme#20171#CN",
            "appversion": "12.22.80",
            "pkg-ver": "38",
            "romver": "38",
            "t": timestamp,
            "sign": sign_value,
            "sg": self._secondary_sign(sg_input, sign_value),
            "user-region": "CN",
            "system-locale": "zh-CN",
            "supported-locales": "zh-CN",
            "locale": "zh-CN;CN",
        }

    def get(self, path: str, params: dict, retries: int = 3) -> bytes:
        query = "&".join(
            f"{quote(str(key), safe='-._~')}={quote(str(value), safe='-._~')}" for key, value in params.items()
        )
        url = HOST + path + ("?" + query if query else "")
        last_error = None
        for attempt in range(retries):
            try:
                request = urllib.request.Request(url, method="GET")
                for name, value in self._headers("GET", path, query).items():
                    request.add_header(name, value)
                request.add_header("Accept-Encoding", "gzip")
                with urllib.request.urlopen(request, timeout=30) as response:
                    data = response.read()
                if data[:2] == b"\x1f\x8b":
                    data = gzip.decompress(data)
                return data
            except (urllib.error.URLError, TimeoutError, OSError, gzip.BadGzipFile) as error:
                last_error = error
                if attempt < retries - 1:
                    time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"请求 OPPO 接口失败: {url} ({last_error})")

    def categories(self) -> list:
        data = self.get(CATEGORY_PATH, {"start": "0", "size": str(PAGE_SIZE)})
        result = []
        seen = set()
        for number, wire, raw, _ in parse_proto(data):
            if number != 3 or wire != 2 or raw is None:
                continue
            card = parse_proto(raw)
            if CATEGORY_CARD not in _class_names(card):
                continue
            category_id = _field_long(card, 103)
            name = _field_string(card, 101)
            if category_id > 0 and name and category_id not in seen:
                seen.add(category_id)
                result.append(Category(category_id, name))
        if not result:
            raise RuntimeError("OPPO 未返回任何软件榜分类")
        return result + list(RANK_CATEGORIES)

    def category_apps(self, category, start: int) -> bytes:
        if category.path:
            page_id = "404" if category.path == RANK_GAME_PATH else "403"
            return self.get(
                category.path,
                {
                    "pageId": page_id,
                    "start": str(start),
                    "size": str(PAGE_SIZE),
                    "showSerialNumber": "true",
                    "installRemoval": "1",
                },
            )
        return self.get(
            CATEGORY_APPS_PATH,
            {"cid": str(category.id), "start": str(start), "size": str(PAGE_SIZE)},
        )


# ---------------------------------------------------------------------------
# Protobuf 解析（只实现 OPPO 榜单用到的部分）
# ---------------------------------------------------------------------------


@dataclass
class Category:
    id: int
    name: str
    path: str = ""


RANK_CATEGORIES = (
    Category(0, "软件热门榜", RANK_APP_PATH),
    Category(0, "游戏热门榜", RANK_GAME_PATH),
)


@dataclass
class AppEntry:
    app_id: int
    version_id: int
    name: str
    package: str
    version_name: str
    version_code: int
    icon: str
    is_ad: bool


def _read_varint(data: bytes, offset: int):
    value = 0
    shift = 0
    while offset < len(data) and shift <= 63:
        part = data[offset]
        offset += 1
        value |= (part & 0x7F) << shift
        if not part & 0x80:
            return value, offset
        shift += 7
    return None


def parse_proto(data: bytes):
    """返回 [(field_number, wire_type, raw_bytes|None, varint|None), ...]。"""
    fields = []
    offset = 0
    while offset < len(data):
        key = _read_varint(data, offset)
        if key is None:
            break
        key_value, offset = key
        number = key_value >> 3
        wire = key_value & 7
        if number <= 0:
            break
        if wire == 0:
            result = _read_varint(data, offset)
            if result is None:
                break
            value, offset = result
            fields.append((number, wire, None, value))
        elif wire == 1:
            if offset + 8 > len(data):
                break
            fields.append((number, wire, data[offset : offset + 8], None))
            offset += 8
        elif wire == 2:
            result = _read_varint(data, offset)
            if result is None:
                break
            length, offset = result
            if length < 0 or offset + length > len(data):
                break
            fields.append((number, wire, data[offset : offset + length], None))
            offset += length
        elif wire == 5:
            if offset + 4 > len(data):
                break
            fields.append((number, wire, data[offset : offset + 4], None))
            offset += 4
        else:
            break
    return fields


def _field_long(fields, number: int, default: int = 0) -> int:
    for field in fields:
        if field[0] == number:
            return field[3] if field[3] is not None else default
    return default


def _field_string(fields, number: int) -> str:
    for field in fields:
        if field[0] == number:
            return field[2].decode("utf-8", "replace") if field[2] is not None else ""
    return ""


def _class_names(fields) -> list:
    return [
        field[2].decode("utf-8", "replace")
        for field in fields
        if field[0] == 127 and field[2] is not None
    ]


def parse_app_entries(data: bytes) -> list:
    """递归遍历响应，提取 ResourceDto（与仓库 parseOppoResources 的判定一致）。"""
    result = []
    seen = set()

    def visit(fields, promoted: bool = False) -> None:
        promoted = promoted or any(
            simple_name in PROMO_CARDS or simple_name.startswith("Ad")
            for simple_name in (name.rsplit(".", 1)[-1] for name in _class_names(fields))
        )
        package = _field_string(fields, 7)
        app_id = _field_long(fields, 1)
        version_code = _field_long(fields, 9)
        if (
            "." in package
            and app_id > 0
            and version_code > 0
            and PACKAGE_RE.match(package)
        ):
            url = _field_string(fields, 22)
            is_ad = promoted or _field_long(fields, 23) > 0 or "ref=com.ad." in url.lower()
            key = (app_id, _field_long(fields, 2), package, version_code, is_ad)
            if key not in seen:
                seen.add(key)
                result.append(
                    AppEntry(
                        app_id=app_id,
                        version_id=_field_long(fields, 2),
                        name=_field_string(fields, 3) or package,
                        package=package,
                        version_name=_field_string(fields, 8),
                        version_code=version_code,
                        icon=_field_string(fields, 14),
                        is_ad=is_ad,
                    )
                )
        for number, wire, raw, _ in fields:
            if wire == 2 and raw is not None:
                child = parse_proto(raw)
                if child:
                    visit(child, promoted)

    visit(parse_proto(data))
    return result


# ---------------------------------------------------------------------------
# 图标下载与落盘
# ---------------------------------------------------------------------------


def _guess_extension(url: str, content_type: str) -> str:
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    if ext in IMAGE_EXTS:
        return ext
    mapping = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }
    return mapping.get(content_type.split(";")[0].strip().lower(), ".png")


def download_icon(app_dir: str, icon_url: str) -> tuple:
    """下载图标，返回 (文件路径, 错误信息)。"""
    if not icon_url.startswith(("http://", "https://")):
        return None, "无图标地址"
    last_error = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(icon_url, method="GET")
            request.add_header("User-Agent", "Mozilla/5.0")
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read()
                content_type = response.headers.get("Content-Type", "")
            if not data:
                return None, "图标内容为空"
            path = os.path.join(app_dir, "icon" + _guess_extension(icon_url, content_type))
            with open(path, "wb") as file:
                file.write(data)
            return path, ""
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last_error = error
            if attempt < 2:
                time.sleep(0.8 * (attempt + 1))
    return None, str(last_error)


def save_app(root: str, category: str, entry: AppEntry) -> str:
    app_dir = os.path.join(root, category, entry.package)
    os.makedirs(app_dir, exist_ok=True)
    version = entry.version_name or (str(entry.version_code) if entry.version_code else "未知")
    with open(os.path.join(app_dir, "appinfo.txt"), "w", encoding="utf-8") as file:
        file.write(f"{entry.name}\n{entry.package}\n{version}\n")
    return app_dir


# ---------------------------------------------------------------------------
# 交互与爬取流程
# ---------------------------------------------------------------------------


def ask_choice(title: str, options: list) -> int:
    print(f"\n{title}")
    for index, option in enumerate(options):
        print(f"  {index}. {option}")
    while True:
        raw = input("请输入序号: ").strip()
        if raw.lower() in ("q", "quit", "exit"):
            raise KeyboardInterrupt
        try:
            value = int(raw)
        except ValueError:
            print("请输入有效的序号。")
            continue
        if 0 <= value < len(options):
            return value
        print("序号超出范围，请重新输入。")


def ask_count() -> int:
    while True:
        raw = input("\n请输入要爬取的软件数量: ").strip()
        try:
            value = int(raw)
        except ValueError:
            print("请输入正整数。")
            continue
        if value > 0:
            return value
        print("数量必须大于 0。")


def crawl_oppo_category(client: OppoClient, root: str, category: Category, limit: int, executor) -> int:
    """爬取单个分类，返回成功写入的软件数。"""
    print(f"\n=== {category.name}（目标 {limit} 个） ===")
    os.makedirs(os.path.join(root, category.name), exist_ok=True)
    seen = set()
    saved = 0
    empty_rounds = 0
    start = 0

    for _ in range(MAX_PAGES):
        if saved >= limit:
            break
        data = client.category_apps(category, start)
        entries = parse_app_entries(data)
        if not entries:
            break

        fresh = []
        for entry in entries:
            if category.path and entry.is_ad:
                continue
            if entry.package in seen:
                continue
            seen.add(entry.package)
            fresh.append(entry)

        if not fresh:
            empty_rounds += 1
            if empty_rounds >= 3:
                break
        else:
            empty_rounds = 0

        for entry in fresh:
            if saved >= limit:
                break
            app_dir = save_app(root, category.name, entry)
            saved += 1
            print(f"[{saved}/{limit}] {entry.name}  {entry.package}  {entry.version_name or entry.version_code}")
            if entry.icon:
                executor.submit(_download_icon_logged, app_dir, entry.icon, entry.name)
        start += PAGE_SIZE
        time.sleep(0.15)

    if saved == 0:
        print(f"{category.name}: 没有获取到数据")
    return saved


_ICON_FAILED = 0
_ICON_LOCK = threading.Lock()


def _download_icon_logged(app_dir: str, icon_url: str, name: str) -> None:
    global _ICON_FAILED
    _, error = download_icon(app_dir, icon_url)
    if error:
        with _ICON_LOCK:
            _ICON_FAILED += 1
        print(f"  图标下载失败: {name} ({error})")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="爬取 AppMarket 榜单数据（当前支持 OPPO 软件榜）")
    parser.add_argument("-o", "--output", default="/tmp", help="输出根目录，默认 /tmp")
    parser.add_argument("--source", help="榜单来源（当前仅支持 OPPO），提供后跳过交互")
    parser.add_argument("--category", help="分类名；'全部' 或空表示所有分类，提供后跳过交互")
    parser.add_argument("--count", type=int, help="每个分类爬取数量，提供后跳过交互")
    args = parser.parse_args(argv)

    print("AppMarket 榜单爬取")
    if args.source:
        source = args.source.strip()
    else:
        source_index = ask_choice("请选择榜单来源:", list(SOURCES))
        source = SOURCES[source_index]
    if source != "OPPO":
        print(f"\n当前仅支持 OPPO 来源，{source} 将在后续版本加入。")
        return 1

    client = OppoClient()
    print(f"\n正在获取 {source} 软件榜分类...")
    try:
        categories = client.categories()
    except Exception as error:  # noqa: BLE001 - 交互脚本需要把错误直接展示给用户
        print(f"获取分类失败: {error}")
        return 1

    if args.category is not None:
        _category = args.category.strip()
        if _category in ("", "全部"):
            selected = categories
            all_mode = True
        else:
            selected = [c for c in categories if c.name == _category]
            if not selected:
                print(f"未找到分类「{_category}」，可用分类：")
                for c in categories:
                    print(f"  - {c.name}")
                return 1
            all_mode = False
    else:
        category_index = ask_choice(
            "请选择软件类型（0 = 全部）:",
            ["全部"] + [category.name for category in categories],
        )
        if category_index == 0:
            selected = categories
            all_mode = True
        else:
            selected = [categories[category_index - 1]]
            all_mode = False

    if args.count is not None:
        if args.count <= 0:
            print("数量必须大于 0。")
            return 1
        limit = args.count
    else:
        limit = ask_count()
    if all_mode:
        print(f"\n将爬取全部 {len(categories)} 个分类，每个分类 {limit} 个软件。")
    else:
        print(f"\n将爬取「{selected[0].name}」分类的 {limit} 个软件。")

    root = os.path.abspath(args.output)
    source_root = os.path.join(root, source)
    os.makedirs(source_root, exist_ok=True)
    print(f"输出目录: {source_root}")

    total_saved = 0
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=8)
    try:
        for index, category in enumerate(selected, 1):
            if all_mode:
                print(f"\n----- 分类 {index}/{len(selected)} -----")
            total_saved += crawl_oppo_category(client, source_root, category, limit, executor)
    except KeyboardInterrupt:
        print("\n已取消。")
        return 130
    finally:
        executor.shutdown(wait=True)

    print(f"\n完成：共爬取 {total_saved} 个软件，输出目录 {source_root}")
    if _ICON_FAILED:
        print(f"有 {_ICON_FAILED} 个图标下载失败（appinfo.txt 已正常保存）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
