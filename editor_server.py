# -*- coding: utf-8 -*-
"""碎片速记本地服务。

把 editor.html 的读写请求落到本项目 assets/data/notes.md。
路径由本脚本所在目录决定，无需在网页里选文件夹。

启动：双击 启动编辑器.bat，或命令行运行 python editor_server.py
访问：http://127.0.0.1:8788/
"""
import io
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
NOTES = os.path.join(BASE, "assets", "data", "notes.md")
EDITOR = os.path.join(BASE, "editor.html")
PORT = 8788


def read_notes():
    if not os.path.exists(NOTES):
        return ""
    with io.open(NOTES, "r", encoding="utf-8") as f:
        return f.read()


def write_notes(content):
    os.makedirs(os.path.dirname(NOTES), exist_ok=True)
    with io.open(NOTES, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)


class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")

    def _send(self, code, body, ctype="text/plain; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self._send(204, "")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/editor.html", "/index.html"):
            with io.open(EDITOR, "r", encoding="utf-8") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif path == "/api/notes":
            payload = json.dumps({"ok": True, "content": read_notes()}, ensure_ascii=False)
            self._send(200, payload, "application/json; charset=utf-8")
        elif path == "/api/ping":
            payload = json.dumps({"ok": True, "notes": NOTES}, ensure_ascii=False)
            self._send(200, payload, "application/json; charset=utf-8")
        else:
            self._send(404, "Not Found")

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/notes":
            self._send(404, "Not Found")
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n <= 0 or n > 2 * 1024 * 1024:
            self._send(413, json.dumps({"ok": False, "error": "invalid size"}, ensure_ascii=False),
                       "application/json; charset=utf-8")
            return
        raw = self.rfile.read(n).decode("utf-8", "replace")
        try:
            write_notes(raw)
            self._send(200, json.dumps({"ok": True}, ensure_ascii=False), "application/json; charset=utf-8")
        except Exception as e:
            self._send(500, json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False),
                       "application/json; charset=utf-8")

    def log_message(self, fmt, *args):
        pass  # 静默，避免刷屏


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print("Notes editor server running at http://127.0.0.1:%d/" % PORT)
    print("Writing to: %s" % NOTES)
    print("Press Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")
        srv.shutdown()


if __name__ == "__main__":
    main()
