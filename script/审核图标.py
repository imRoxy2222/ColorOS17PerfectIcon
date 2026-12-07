#!/usr/bin/env python3
"""图标审核工具：浏览器逐条预览图标素材，点按钮自动添加并提交 git。

素材默认目录为 /tmp/OPPO，其下每个子目录是一个分类（视频播放、实用工具等），
分类内每个子目录是一个应用（包名）。

用法：
    python3 script/审核图标.py [--port 8765] [--src /tmp/OPPO]
然后浏览器打开 http://localhost:8765
"""
import argparse
import hashlib
import json
import mimetypes
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

REPO = Path(__file__).resolve().parent.parent
UX = REPO / "my_product/media/theme/uxicons/hdpi"
THEME = REPO / "my_product/media/theme"
ALL_APPS = THEME / "allApps.xml"
DRAWABLE = THEME / "drawableMapping.xml"
NIGHT_FILL = THEME / "uxicons/night_fill.list"
DEDUPE_LIST = REPO / "dedupe.list"
BLOBS = REPO / "dedupe_blobs"
STATE = Path(os.environ.get("ICON_REVIEW_STATE", "/tmp/icon_review_state.json"))

CORE = ["recfg.png", "recbg.png", "rec_night.png"]
SRC = Path(os.environ.get("ICON_SRC", "/tmp/OPPO"))


def load_lists():
    night = {l.strip() for l in NIGHT_FILL.read_text(encoding="utf-8").splitlines() if l.strip()}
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


def categories():
    return sorted(p.name for p in SRC.iterdir() if p.is_dir())


def packages(cat):
    base = SRC / cat
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir())


def all_items():
    """按分类顺序展开所有应用，返回 [(分类, 包名), ...]。"""
    return [(c, p) for c in categories() for p in packages(c)]


def appinfo(cat, pkg):
    f = SRC / cat / pkg / "appinfo.txt"
    lines = [l.strip() for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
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


def same_as_repo(cat, pkg):
    """仓库已有该应用，且三件套与本次素材逐字节一致时，视为已处理。"""
    repo = UX / pkg
    if not repo.is_dir():
        return False
    src = SRC / cat / pkg
    for n in CORE:
        s = src / n
        r = resolve(pkg, n, repo)
        if s is None or not s.exists() or r is None or md5(s) != md5(r):
            return False
    return True


def run(cmd):
    r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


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
        return
    lines = text.splitlines()
    out = []
    for line in lines:
        if line.strip() == closing:
            out.append(newline)
        out.append(line)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def apply_decision(cat, pkg, choice):
    name, _ = appinfo(cat, pkg)
    is_existing = (UX / pkg).is_dir()
    if choice == "skip":
        return True, "已跳过"

    src_dir = SRC / cat / pkg
    dst = UX / pkg
    dst.mkdir(parents=True, exist_ok=True)
    for n in CORE:
        src_file = src_dir / n
        if not src_file.exists():
            return False, f"源文件缺失：{src_file}"
        (dst / n).write_bytes(src_file.read_bytes())

    ensure_entry(ALL_APPS, f'package="{pkg}"',
                 f'    <icon name="{pkg}" package="{pkg}"/>', "</iconinfo>")
    ensure_entry(DRAWABLE, f'package="{pkg}"',
                 f'    <item package="{pkg}"/>', "</packageInfo>")

    strip_list_entries(pkg)

    code, out = run([sys.executable, "script/生成图标去重清单.py"])
    if code != 0:
        return False, "去重失败：\n" + out
    code, out = run([sys.executable, "script/检查图标适配.py", "--assets", "--pkg", pkg])
    if code != 0:
        return False, "校验未通过：\n" + out

    run(["git", "add", "-A"])
    code, diff = run(["git", "diff", "--cached", "--quiet"])
    if code != 0:
        msg = f"feat: 适配{name}({pkg})" if not is_existing else f"feat: 更新{name}({pkg})图标素材"
        code, out = run(["git", "commit", "-q", "-m", msg])
        if code != 0:
            return False, "提交失败：\n" + out
        return True, msg
    return True, "素材无变化，未提交"


def cell(cat, pkg, row, fname, label):
    base = (UX / pkg) if row == "repo" else (SRC / cat / pkg)
    if row == "repo":
        if resolve(pkg, fname, base) is None:
            return '<div class="cell"><div class="ph">缺失</div><span>%s</span></div>' % label
    url = f"/img?cat={quote(cat)}&pkg={quote(pkg)}&row={row}&name={quote(fname)}"
    return '<div class="cell"><div class="thumb"><img src="%s" alt="%s"></div><span>%s</span></div>' % (url, label, label)


def page(cat, pkg, idx, total, decisions, done):
    name, version = appinfo(cat, pkg)
    existing = (UX / pkg).is_dir()

    src_cells = cell(cat, pkg, "src", "icon.png", "icon") + "".join(
        cell(cat, pkg, "src", f, f[:-4]) for f in CORE)

    if existing:
        repo_cells = '<div class="slot"></div>' + "".join(
            cell(cat, pkg, "repo", f, f[:-4]) for f in CORE)
        grid = ('<div class="tag repo">仓库原有</div>' + repo_cells
                + '<div class="tag src">本次处理</div>' + src_cells)
    else:
        grid = '<div class="tag src">本次处理</div>' + src_cells

    tabs = "".join(
        '<a class="%s" href="/?start=%s">%s <em>%d</em></a>' % (
            "active" if c == cat else "", quote(c), c, len(packages(c)))
        for c in categories())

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
    <span class="badge {'new' if not existing else ''}">{'新增应用' if not existing else '已有适配'}</span>
    <span class="meta">{cat} · 已完成 {done}/{total}</span>
  </div>
  <nav class="cats">{tabs}</nav>
</header>
<main><div class="grid">{grid}</div><div id="log"></div></main>
<footer>{buttons}</footer>
<script>
const CAT={json.dumps(cat, ensure_ascii=False)}, PKG={json.dumps(pkg)};
async function decide(choice){{
  document.querySelectorAll('button').forEach(b=>b.disabled=true);
  const r=await fetch('/decide',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{cat:CAT,pkg:PKG,choice}})}});
  const t=await r.text();
  if(r.ok){{location.reload();}}else{{document.getElementById('log').textContent=t;document.querySelectorAll('button').forEach(b=>b.disabled=false);}}
}}
document.addEventListener('keydown',e=>{{
  if(e.key==='a'||e.key==='A')decide('add');
  if(e.key==='s'||e.key==='S')decide('skip');
}});
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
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
        if parsed.path == "/img":
            q = parse_qs(parsed.query)
            cats = categories()
            cat = q.get("cat", [cats[0] if cats else ""])[0]
            pkg = q.get("pkg", [""])[0]
            row = q.get("row", ["src"])[0]
            fname = q.get("name", [""])[0]
            base = (UX / pkg) if row == "repo" else (SRC / cat / pkg)
            p = resolve(pkg, fname, base) if row == "repo" else (base / fname)
            if p is None or not p.exists():
                self.send_error(404)
                return
            data = p.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(str(p))[0] or "image/png")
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
        if start in categories():
            for j, (c, _) in enumerate(items):
                if c == start:
                    i = j
                    break
        auto = 0
        while i < len(items):
            c, p = items[i]
            if p in decisions:
                i += 1
                continue
            if same_as_repo(c, p):
                decisions[p] = "same"
                auto += 1
                i += 1
                continue
            break
        if auto:
            save_state(s)
        if not items or i >= len(items):
            self.send_html('<!doctype html><meta charset=utf-8><div style="font-family:sans-serif;padding:24px">'
                           '<h2>全部审核完成</h2></div>')
            return
        done = sum(1 for _, p in items if p in decisions)
        cat, pkg = items[i]
        self.send_html(page(cat, pkg, i + 1, len(items), decisions, done))

    def do_POST(self):
        if self.path != "/decide":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        cat = payload.get("cat", default_cat())
        pkg = payload.get("pkg", "")
        choice = payload.get("choice", "")
        if cat not in categories() or pkg not in packages(cat) or choice not in ("add", "source", "skip"):
            self.send_error(400, "bad request")
            return
        ok, msg = apply_decision(cat, pkg, choice)
        if ok:
            s = state()
            s["decisions"][pkg] = choice
            save_state(s)
            self.send_response(200)
            self.send_header("Content-Length", str(len(msg.encode())))
            self.end_headers()
            self.wfile.write(msg.encode())
        else:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(msg.encode())


def main():
    global SRC
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--src", default=str(SRC))
    args = ap.parse_args()
    SRC = Path(args.src)
    srv = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    print(f"素材目录: {SRC}")
    print(f"预览地址: http://localhost:{args.port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
