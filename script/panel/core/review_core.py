#!/usr/bin/env python3
"""图标审核工具：浏览器逐条预览图标素材，点按钮自动添加并提交 git。

素材默认目录为 /tmp/crawl_out，按 <厂商>/<分类>/<包名> 组织（例如
/tmp/crawl_out/OPPO/视频播放/com.example.app），也兼容少一层的
<分类>/<包名> 或直接平铺 <包名> 的目录结构。

用法：
    PYTHONPATH=script python3 -m panel.core.review_core [--port 8770] [--src /tmp/crawl_out]
日常请用面板「审核 → 图标审核」，已并入主面板，不再单独起端口。
"""

import argparse
import contextlib
import fcntl
import hashlib
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

REPO = Path(__file__).resolve().parents[3]
SCRIPT = Path(__file__).resolve().parents[2]
UX = REPO / "my_product/media/theme/uxicons/hdpi"
THEME = REPO / "my_product/media/theme"
ALL_APPS = THEME / "allApps.xml"
NIGHT_FILL = THEME / "uxicons/night_fill.list"
DEDUPE_LIST = REPO / "dedupe.list"
BLOBS = REPO / "dedupe_blobs"
STATE = Path(os.environ.get("ICON_REVIEW_STATE", "/tmp/icon_review_state.json"))

CORE = ["recfg.png", "recbg.png", "rec_night.png"]
SRC = Path(os.environ.get("ICON_SRC", "/tmp/crawl_out"))


def load_lists():
    night = {
        l.strip()
        for l in NIGHT_FILL.read_text(encoding="utf-8").splitlines()
        if l.strip()
    }
    dedupe = {}
    for line in DEDUPE_LIST.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2:
            dedupe[parts[0]] = parts[1]
    return night, dedupe


def resolve(pkg, name, base_dir):
    p = base_dir / name
    if p.exists():
        return p
    night, dedupe = load_lists()
    key = f"{pkg}/{name}"
    if key in night:
        alt = base_dir / name.replace("rec_night", "recfg")
        if alt.exists():
            return alt
    if key in dedupe:
        b = BLOBS / dedupe[key]
        if b.exists():
            return b
    return None


def is_pkg(d):
    return any((d / n).exists() for n in ("appinfo.txt", "icon.png") + tuple(CORE))


# 素材目录扫描结果缓存：groups()/packages() 要 stat 上万个目录，每次请求重扫会拖慢图片加载
_SCAN_CACHE = {"key": None, "t": 0.0, "groups": None, "items": None}
_PKG_CACHE = {"key": None, "t": 0.0, "data": {}}
SCAN_TTL = 30.0


def groups():
    """返回所有素材分组（相对 SRC 的路径），如 OPPO/视频播放。"""
    now = time.time()
    if (
        _SCAN_CACHE["key"] == str(SRC)
        and _SCAN_CACHE["groups"] is not None
        and now - _SCAN_CACHE["t"] < SCAN_TTL
    ):
        return _SCAN_CACHE["groups"]
    if not SRC.is_dir():
        return []
    out = []

    def walk(d, depth):
        try:
            subs = [p for p in d.iterdir() if p.is_dir()]
        except OSError:
            return
        if any(is_pkg(s) for s in subs):
            out.append(str(d.relative_to(SRC)) if d != SRC else ".")
            return
        if depth >= 4:
            return
        for s in subs:
            walk(s, depth + 1)

    walk(SRC, 0)
    out = sorted(out)
    _SCAN_CACHE.update(key=str(SRC), t=now, groups=out, items=None)
    _PKG_CACHE.update(key=str(SRC), t=now, data={})
    return out


def packages(group):
    now = time.time()
    if _PKG_CACHE["key"] == str(SRC) and now - _PKG_CACHE["t"] < SCAN_TTL:
        got = _PKG_CACHE["data"].get(group)
        if got is not None:
            return got
    base = SRC if group == "." else SRC / group
    if not base.is_dir():
        return []
    out = sorted(p.name for p in base.iterdir() if p.is_dir() and is_pkg(p))
    if _PKG_CACHE["key"] == str(SRC):
        _PKG_CACHE["data"][group] = out
    return out


def group_dir(group):
    return SRC if group == "." else SRC / group


def all_items():
    """按分组顺序展开所有应用，返回 [(分组, 包名), ...]。"""
    now = time.time()
    if (
        _SCAN_CACHE["key"] == str(SRC)
        and _SCAN_CACHE["items"] is not None
        and now - _SCAN_CACHE["t"] < SCAN_TTL
    ):
        return _SCAN_CACHE["items"]
    items = [(g, p) for g in groups() for p in packages(g)]
    _SCAN_CACHE.update(key=str(SRC), t=now, items=items)
    return items


def appinfo(group, pkg):
    f = group_dir(group) / pkg / "appinfo.txt"
    lines = (
        [l.strip() for l in f.read_text(encoding="utf-8").splitlines()]
        if f.exists()
        else []
    )
    name = lines[0] if lines else pkg
    version = lines[2] if len(lines) > 2 else ""
    return name, version


def state():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"decisions": {}}


def save_state(s):
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")


def md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


def src_fp(group, pkg):
    """本次素材三件套的指纹：素材变化后旧决定自动失效，重新进入审核。"""
    base = group_dir(group) / pkg
    h = hashlib.md5()
    for n in CORE:
        p = base / n
        h.update(md5(p).encode() if p.exists() else b"missing")
    return h.hexdigest()


def is_decided(decisions, group, pkg):
    d = decisions.get(pkg)
    return isinstance(d, dict) and d.get("fp") == src_fp(group, pkg)


def same_as_repo(group, pkg):
    """仓库已有该应用，且三件套与本次素材逐字节一致时，视为已处理。

    只认已提交进 HEAD 的素材：未提交的残留目录不参与自动跳过。
    """
    repo = UX / pkg
    if not repo.is_dir():
        return False
    rel = f"my_product/media/theme/uxicons/hdpi/{pkg}"
    if not run(["git", "ls-tree", "-r", "--name-only", "HEAD", "--", rel])[1].strip():
        return False
    src = group_dir(group) / pkg
    for n in CORE:
        s = src / n
        r = resolve(pkg, n, repo)
        if s is None or not s.exists() or r is None or md5(s) != md5(r):
            return False
    return True


def run(cmd):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SCRIPT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, env=env)
    out = (r.stdout or "") + (r.stderr or "")
    try:
        with open("/tmp/icon_review.log", "a", encoding="utf-8") as f:
            f.write(f"$ {' '.join(cmd)}\n[exit {r.returncode}]\n{out}\n\n")
    except OSError:
        pass
    return r.returncode, out


GIT_LOCK = threading.Lock()
INDEX_LOCK = REPO / ".git/index.lock"


def lock_holders():
    """找出仍占用 .git/index.lock 的进程。"""
    pids = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        fd_dir = f"/proc/{pid}/fd"
        try:
            for fd in os.listdir(fd_dir):
                try:
                    target = os.readlink(f"{fd_dir}/{fd}")
                except OSError:
                    continue
                if target.endswith(".git/index.lock"):
                    pids.append(int(pid))
                    break
        except OSError:
            continue
    return pids


def clear_stale_lock(min_age=3.0):
    """清理无进程占用且超过指定时间的 index.lock（crash 残留）。"""
    if not INDEX_LOCK.exists():
        return False
    try:
        age = time.time() - INDEX_LOCK.stat().st_mtime
    except OSError:
        return False
    if age < min_age or lock_holders():
        return False
    try:
        INDEX_LOCK.unlink()
    except OSError:
        return False
    try:
        with open("/tmp/icon_review.log", "a", encoding="utf-8") as f:
            f.write(f"[清理残留锁] {INDEX_LOCK}\n")
    except OSError:
        pass
    return True


def git(*args, retries=12):
    code, out = 1, ""
    for attempt in range(retries):
        if args and args[0] in ("add", "commit"):
            clear_stale_lock(3.0)
        code, out = run(["git", *args])
        if code == 0:
            return code, out
        if "index.lock" in out and "File exists" in out:
            if clear_stale_lock(0.0):
                continue
            time.sleep(0.5)
            continue
        return code, out
    return code, out


@contextlib.contextmanager
def repo_lock(timeout=20.0):
    """跨进程文件锁：多个审核实例同时操作仓库时串行化 git。"""
    f = open("/tmp/icon_review_git.lock", "w")
    end = time.time() + timeout
    try:
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() > end:
                    raise RuntimeError("等待其它审核实例的 git 操作超时")
                time.sleep(0.2)
        yield
    finally:
        try:
            fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            pass
        f.close()


def strip_list_entries(pkg):
    """移除该应用三张核心文件在 night_fill / dedupe 中的旧记录，避免安装时被旧数据覆盖。"""
    keys = {f"{pkg}/{n}" for n in CORE}
    for path in (NIGHT_FILL, DEDUPE_LIST):
        lines = path.read_text(encoding="utf-8").splitlines()
        kept = [l for l in lines if not (l.split() and l.split()[0] in keys)]
        if len(kept) != len(lines):
            path.write_text("\n".join(kept) + "\n", encoding="utf-8")


def ensure_entry(path, needle, newline, closing):
    text = path.read_text(encoding="utf-8")
    if needle in text:
        return False
    lines = text.splitlines()
    out = []
    for line in lines:
        if line.strip() == closing:
            out.append(newline)
        out.append(line)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return True


def apply_decision(group, pkg, choice):
    name, _ = appinfo(group, pkg)
    is_existing = (UX / pkg).is_dir()
    if choice == "skip":
        return True, "已跳过"

    src_dir = group_dir(group) / pkg
    dst = UX / pkg
    dst.mkdir(parents=True, exist_ok=True)
    changed = False
    for n in CORE:
        src_file = src_dir / n
        if not src_file.exists():
            return False, f"源文件缺失：{src_file}"
        new = src_file.read_bytes()
        target = dst / n
        old = target.read_bytes() if target.exists() else None
        target.write_bytes(new)
        if new != old:
            changed = True

    changed |= ensure_entry(
        ALL_APPS,
        f'package="{pkg}"',
        f'    <icon name="{pkg}" package="{pkg}"/>',
        "</iconinfo>",
    )

    strip_list_entries(pkg)

    code, out = run([sys.executable, "-m", "panel.core.dedupe"])
    if code != 0:
        return False, "去重失败：\n" + out
    code, out = run(
        [sys.executable, "-m", "panel.core.check", "--assets", "--pkg", pkg]
    )
    if code != 0:
        return False, "校验未通过：\n" + out

    with GIT_LOCK, repo_lock():
        _, head_before = git("rev-parse", "HEAD")
        code, out = git("add", "-A", "--", "my_product", "dedupe.list", "dedupe_blobs")
        if code != 0:
            return False, "git add 失败：\n" + out
        code, _ = git("diff", "--cached", "--quiet")
        if code == 0:
            git(
                "add",
                "-f",
                str(dst),
                str(ALL_APPS),
                str(NIGHT_FILL),
                str(DEDUPE_LIST),
            )
            code, _ = git("diff", "--cached", "--quiet")
        if code == 0:
            if not changed:
                return True, "素材无变化，未提交"
            return False, "检测到素材变更但未能暂存，已取消本次提交（详见 /log）"
        msg = (
            f"feat: 适配{name}({pkg})"
            if not is_existing
            else f"feat: 更新{name}({pkg})图标素材"
        )
        code, out = git("commit", "-m", msg)
        if code != 0:
            return False, "提交失败：\n" + out
        _, head_after = git("rev-parse", "HEAD")
        if head_after.strip() == head_before.strip():
            return False, "提交后 HEAD 未变化：\n" + out
        return True, msg


def icon_name(group, pkg):
    """原始图标可能是 icon.png / icon.webp / icon.jpg 等，返回实际文件名。"""
    d = group_dir(group) / pkg
    for n in ("icon.png", "icon.webp", "icon.jpg", "icon.jpeg", "icon.gif"):
        if (d / n).exists():
            return n
    return "icon.png"


def mime_of(path):
    head = path.open("rb").read(12)
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def cell(group, pkg, row, fname, label):
    base = (UX / pkg) if row == "repo" else (group_dir(group) / pkg)
    if row == "repo":
        if resolve(pkg, fname, base) is None:
            return (
                '<div class="cell"><div class="ph">缺失</div><span>%s</span></div>'
                % label
            )
    url = f"/img?group={quote(group)}&pkg={quote(pkg)}&row={row}&name={quote(fname)}"
    return (
        '<div class="cell"><div class="thumb"><img src="%s" alt="%s"></div><span>%s</span></div>'
        % (url, label, label)
    )


def page(group, pkg, idx, total, done):
    name, version = appinfo(group, pkg)
    existing = (UX / pkg).is_dir()

    src_cells = cell(group, pkg, "src", icon_name(group, pkg), "icon") + "".join(
        cell(group, pkg, "src", f, f[:-4]) for f in CORE
    )

    if existing:
        repo_cells = '<div class="slot"></div>' + "".join(
            cell(group, pkg, "repo", f, f[:-4]) for f in CORE
        )
        grid = (
            '<div class="tag repo">仓库原有</div>'
            + repo_cells
            + '<div class="tag src">本次处理</div>'
            + src_cells
        )
    else:
        grid = '<div class="tag src">本次处理</div>' + src_cells

    tabs = "".join(
        '<a class="%s" href="/?start=%s">%s <em>%d</em></a>'
        % ("active" if g == group else "", quote(g), g, len(packages(g)))
        for g in groups()
    )

    buttons = '<button class="ok" onclick="decide(\'add\')">添加</button>'
    if existing:
        buttons = '<button class="ok" onclick="decide(\'source\')">用 source</button>'
    buttons += '<button class="skip" onclick="decide(\'skip\')">跳过</button>'

    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>图标审核 {idx}/{total}</title>
<style>
html,body{{height:100%}}
body{{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;margin:0;background:#fafafa;color:#222;display:flex;flex-direction:column}}
header{{flex:0 0 auto;background:#fff;border-bottom:1px solid #e5e5e5}}
.title{{padding:14px 24px 10px;display:flex;align-items:center;justify-content:center;gap:14px;flex-wrap:wrap}}
h1{{font-size:18px;margin:0}}
.meta{{color:#666;font-size:13px}}
.badge{{font-size:12px;font-weight:600;padding:3px 10px;border-radius:6px;background:#fef3c7;color:#b45309;border:1px solid #fcd34d}}
.badge.new{{background:#dcfce7;color:#15803d;border-color:#86efac}}
.cats{{padding:0 24px 12px;display:flex;justify-content:center;gap:8px;flex-wrap:wrap}}
.cats a{{font-size:13px;color:#475569;text-decoration:none;padding:5px 12px;border-radius:6px;border:1px solid #e2e8f0;background:#fff}}
.cats a.active{{background:#1d4ed8;border-color:#1d4ed8;color:#fff}}
.cats em{{font-style:normal;opacity:.7;font-size:12px}}
main{{flex:1 1 auto;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:20px;padding:24px;overflow:auto}}
.grid{{display:grid;grid-template-columns:auto 150px 150px 150px 150px;gap:14px 18px;justify-content:center;align-items:center}}
.tag{{justify-self:end;font-size:13px;font-weight:600;padding:4px 14px;border-radius:6px;letter-spacing:.5px;white-space:nowrap}}
.tag.repo{{background:#fff7ed;color:#b45309;border:1px solid #fed7aa}}
.tag.src{{background:#f0fdf4;color:#15803d;border:1px solid #bbf7d0}}
.slot{{width:150px;height:150px}}
.cell{{width:150px;text-align:center;font-size:12px;color:#444}}
.thumb,.ph{{width:150px;height:150px;border-radius:0;border:1px solid #ddd;
background-color:#fff;background-image:conic-gradient(#e6e6e6 25%,#fff 25% 50%,#e6e6e6 50% 75%,#fff 75%);background-size:16px 16px;display:flex;align-items:center;justify-content:center;overflow:hidden}}
.thumb img{{width:100%;height:100%;object-fit:contain}}
.ph{{color:#999;background:#f0f0f0}}
.cell span{{display:block;margin-top:6px}}
footer{{flex:0 0 auto;background:#fff;border-top:1px solid #e5e5e5;padding:14px 24px;display:flex;gap:12px;align-items:center;justify-content:center}}
button{{font-size:15px;padding:10px 26px;border-radius:8px;border:1px solid transparent;cursor:pointer}}
button.ok{{background:#16a34a;color:#fff}}
button.skip{{background:#fff;border-color:#cbd5e1;color:#475569}}
button:disabled{{opacity:.5;cursor:wait}}
.note{{color:#666;font-size:13px}}
#log{{white-space:pre-wrap;font-size:12px;color:#b91c1c;max-height:240px;overflow:auto}}
</style></head><body>
<header>
  <div class="title">
    <h1>{idx}/{total} · {name}</h1>
    <span class="meta">{pkg} {version}</span>
    <span class="badge {"new" if not existing else ""}">{"新增应用" if not existing else "已有适配"}</span>
    <span class="meta">{group} · 已完成 {done}/{total}</span>
  </div>
  <nav class="cats">{tabs}</nav>
</header>
<main><div class="grid">{grid}</div><div id="log"></div></main>
<footer>{buttons}</footer>
<script>
const GROUP={json.dumps(group, ensure_ascii=False)}, PKG={json.dumps(pkg)};
async function decide(choice){{
  document.querySelectorAll('button').forEach(b=>b.disabled=true);
  const r=await fetch('/decide',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{group:GROUP,pkg:PKG,choice}})}});
  const t=await r.text();
  if(r.ok){{location.reload();}}else{{document.getElementById('log').textContent=t;document.querySelectorAll('button').forEach(b=>b.disabled=false);}}
}}
document.addEventListener('keydown',e=>{{
  if(e.key==='a'||e.key==='A')decide('add');
  if(e.key==='s'||e.key==='S')decide('skip');
}});
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_html(self, html, code=200):
        data = html.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/quit":
            self.send_html("已停止")
            os._exit(0)
        if parsed.path == "/log":
            try:
                data = Path("/tmp/icon_review.log").read_text(encoding="utf-8")
            except OSError:
                data = "暂无日志"
            body = data.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/unlock":
            removed = clear_stale_lock(0.0)
            self.send_html("已清理 index.lock" if removed else "未清理（无锁或仍被占用）")
            return
        if parsed.path == "/img":
            q = parse_qs(parsed.query)
            group = q.get("group", ["."])[0]
            pkg = q.get("pkg", [""])[0]
            row = q.get("row", ["src"])[0]
            fname = q.get("name", [""])[0]
            base = (UX / pkg) if row == "repo" else (group_dir(group) / pkg)
            p = resolve(pkg, fname, base) if row == "repo" else (base / fname)
            if p is None or not p.exists():
                self.send_error(404)
                return
            data = p.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime_of(p))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        q = parse_qs(parsed.query)
        start = q.get("start", [""])[0]
        items = all_items()
        s = state()
        decisions = s["decisions"]
        i = 0
        if start in groups():
            for j, (g, _) in enumerate(items):
                if g == start:
                    i = j
                    break
        auto = 0
        while i < len(items):
            g, p = items[i]
            if is_decided(decisions, g, p):
                i += 1
                continue
            decisions.pop(p, None)
            if same_as_repo(g, p):
                decisions[p] = {"choice": "same", "fp": src_fp(g, p)}
                auto += 1
                i += 1
                continue
            break
        if auto:
            save_state(s)
        if not items or i >= len(items):
            self.send_html(
                '<!doctype html><meta charset=utf-8><div style="font-family:sans-serif;padding:24px">'
                f"<h2>全部审核完成（素材目录：{SRC}）</h2></div>"
            )
            return
        done = sum(1 for g, p in items if is_decided(decisions, g, p))
        group, pkg = items[i]
        self.send_html(page(group, pkg, i + 1, len(items), done))

    def do_POST(self):
        if self.path != "/decide":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        gs = groups()
        group = payload.get("group") or (gs[0] if gs else "")
        pkg = payload.get("pkg", "")
        choice = payload.get("choice", "")
        if (
            group not in gs
            or pkg not in packages(group)
            or choice not in ("add", "source", "skip")
        ):
            self.send_error(400, "bad request")
            return
        ok, msg = apply_decision(group, pkg, choice)
        if ok:
            s = state()
            s["decisions"][pkg] = {"choice": choice, "fp": src_fp(group, pkg)}
            save_state(s)
            self.send_response(200)
            self.send_header("Content-Length", str(len(msg.encode())))
            self.end_headers()
            self.wfile.write(msg.encode())
        else:
            body = msg.encode()
            self.send_response(500)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


def main():
    global SRC
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--src", default=str(SRC))
    args = ap.parse_args()
    SRC = Path(args.src)
    clear_stale_lock(1.0)
    srv = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    print(f"素材目录: {SRC}")
    print(f"预览地址: http://localhost:{args.port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
