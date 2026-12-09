"""管理面板 HTTP 服务。"""

from __future__ import annotations

import argparse
import importlib
import json
import mimetypes
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import BASE, ICONFORGE, UI, actions, review
from .jobs import JobRunner

JOB = JobRunner()
EVAL_DIR = ICONFORGE / "crawl_out_eval"
CATEGORIES = {"at": 0.0, "data": [], "error": ""}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ColorOSPanel/1.0"

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _text(self, code, text):
        self._send(code, str(text).encode("utf-8"), "text/plain; charset=utf-8")

    def _file(self, path: Path, ctype):
        if not path.is_file():
            return self._json(404, {"error": "not found"})
        self._send(200, path.read_bytes(), ctype)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 1_000_000:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/":
            return self._file(UI / "index.html", "text/html; charset=utf-8")
        if path == "/app.js":
            return self._file(UI / "app.js", "text/javascript; charset=utf-8")
        if path == "/style.css":
            return self._file(UI / "style.css", "text/css; charset=utf-8")
        if path == "/api/actions":
            return self._json(200, actions.public_schema())
        if path == "/api/categories":
            return self._categories()
        if path == "/api/job":
            query = parse_qs(parsed.query)
            try:
                offset = int(query.get("offset", ["0"])[0])
            except ValueError:
                offset = 0
            return self._json(200, JOB.snapshot(offset))
        if path in ("/review", "/review/"):
            return self._review(parsed)
        if path == "/log":
            return self._text(200, review.log_text())
        if path == "/unlock":
            removed = review.unlock()
            return self._text(200, "已清理 index.lock" if removed else "未清理（无锁或仍被占用）")
        if path == "/img":
            return self._img(parsed)
        if path.startswith("/report/"):
            return self._report(path[len("/report/"):])
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            data = self._read_json()
        except Exception as exc:
            return self._json(400, {"error": f"bad json: {exc}"})

        if path == "/api/run":
            action_id = data.get("action")
            values = data.get("values") or {}
            if not isinstance(values, dict):
                return self._json(400, {"error": "values 必须是对象"})
            try:
                actions.build_argv(action_id, values)
                JOB.start(action_id, values)
            except RuntimeError:
                return self._json(409, {"error": "BUSY"})
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            except Exception as exc:
                return self._json(500, {"error": str(exc)})
            return self._json(200, {"ok": True, "action": action_id})

        if path == "/api/cancel":
            return self._json(200, {"ok": JOB.cancel()})

        if path == "/decide":
            ok, message = review.decide(
                str(data.get("group") or ""),
                str(data.get("pkg") or ""),
                str(data.get("choice") or ""),
            )
            return self._text(200 if ok else 500, message)

        return self._json(404, {"error": "not found"})

    def _categories(self):
        now = time.time()
        ttl = 600 if CATEGORIES["data"] else 60
        if now - CATEGORIES["at"] < ttl:
            return self._json(200, {
                "categories": CATEGORIES["data"],
                "error": CATEGORIES["error"],
            })

        try:
            if str(BASE) not in sys.path:
                sys.path.insert(0, str(BASE))
            crawler = importlib.import_module("panel.core.crawl")
            names = [category.name for category in crawler.OppoClient().categories()]
            CATEGORIES.update(at=now, data=names, error="")
        except Exception as exc:
            CATEGORIES.update(at=now, data=[], error=str(exc))
        return self._json(200, {
            "categories": CATEGORIES["data"],
            "error": CATEGORIES["error"],
        })

    def _review(self, parsed):
        query = parse_qs(parsed.query)
        src = query.get("src", [""])[0]
        if src:
            review.set_src(src)
        start = query.get("start", [""])[0]
        html = review.render(start).replace('href="/?start=', 'href="/review?start=')
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def _img(self, parsed):
        query = parse_qs(parsed.query)
        group = query.get("group", ["."])[0]
        pkg = query.get("pkg", [""])[0]
        row = query.get("row", ["src"])[0]
        name = query.get("name", [""])[0]
        result = review.img(group, pkg, row, name)
        if result is None:
            return self._json(404, {"error": "not found"})
        data, mime = result
        self._send(200, data, mime)

    def _report(self, rel):
        root = EVAL_DIR.resolve()
        try:
            target = (EVAL_DIR / rel).resolve()
            target.relative_to(root)
        except (OSError, ValueError):
            return self._json(404, {"error": "not found"})
        if not target.is_file():
            return self._json(404, {"error": "not found"})
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), ctype)


def main(argv=None):
    parser = argparse.ArgumentParser(description="ColorOS 图标脚本管理面板")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8780, help="监听端口，默认 8780")
    args = parser.parse_args(argv)

    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 1
    server.daemon_threads = True
    print(f"管理面板：http://{args.host}:{args.port}")
    print("Ctrl+C 退出")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        JOB.cancel()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
