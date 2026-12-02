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
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
NOTES = os.path.join(BASE, "assets", "data", "notes.md")
EDITOR = os.path.join(BASE, "editor.html")
PORT = 8788

# git 命令环境：禁止交互式账号密码输入（避免卡死），用本机已缓存的凭据
GIT_ENV = os.environ.copy()
GIT_ENV["GIT_TERMINAL_PROMPT"] = "0"


def read_notes():
    if not os.path.exists(NOTES):
        return ""
    with io.open(NOTES, "r", encoding="utf-8") as f:
        return f.read()


def write_notes(content):
    os.makedirs(os.path.dirname(NOTES), exist_ok=True)
    with io.open(NOTES, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)


def run_git(args, timeout=120):
    """在项目根目录执行一条 git 命令，返回 (返回码, 合并输出)。"""
    try:
        p = subprocess.run(
            ["git"] + args,
            cwd=BASE,
            env=GIT_ENV,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
        out = p.stdout.decode("utf-8", "replace").strip()
        return p.returncode, out
    except subprocess.TimeoutExpired:
        return -1, "命令超时（%d 秒）" % timeout
    except FileNotFoundError:
        return -1, "找不到 git，请确认已安装 Git 并加入 PATH"
    except Exception as e:
        return -1, "执行异常：%s" % e


def do_publish(message, push=False):
    """按顺序执行 add -> commit -> push（push 可选），逐步记录结果。"""
    message = (message or "碎片更新").strip()[:100]
    steps = []

    code, out = run_git(["add", "-A"])
    steps.append({"name": "git add -A", "code": code, "out": out or "(无输出)"})
    if code != 0:
        return {"ok": False, "steps": steps, "msg": "暂存失败"}

    # 用系统临时目录下的 UTF-8 文件传 message，避免 Windows 下 argv 中文乱码，
    # 同时避免临时文件落在仓库根目录被 git add -A 收走 / 进程异常退出时残留。
    fd, msg_file = tempfile.mkstemp(prefix="git_commit_msg_", suffix=".tmp")
    try:
        with io.open(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(message)
        # 没有改动时 commit 会返回 1，属正常情况，继续尝试 push
        code, out = run_git(["commit", "-F", msg_file])
    finally:
        try:
            os.remove(msg_file)
        except Exception:
            pass
    steps.append({"name": "git commit", "code": code, "out": out or "(无输出)"})
    if code != 0 and "nothing to commit" not in out and "no changes added" not in out:
        return {"ok": False, "steps": steps, "msg": "提交失败（可能是 git 未配置用户名/邮箱）"}

    if push:
        code, out = run_git(["push", "origin", "main"], timeout=180)
        steps.append({"name": "git push", "code": code, "out": out or "(无输出)"})
        if code != 0:
            return {"ok": False, "steps": steps, "msg": "推送失败（检查网络 / GitHub 凭据）"}
        return {"ok": True, "steps": steps, "msg": "已推送，约 1 分钟后线上可见"}

    return {"ok": True, "steps": steps, "msg": "已提交到本地，未推送（可稍后手动 push）"}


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

    def _send_json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def do_OPTIONS(self):
        self._send(204, "")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/editor.html", "/index.html"):
            with io.open(EDITOR, "r", encoding="utf-8") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif path == "/api/notes":
            self._send_json(200, {"ok": True, "content": read_notes()})
        elif path == "/api/ping":
            self._send_json(200, {"ok": True, "notes": NOTES})
        else:
            self._send(404, "Not Found")

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0

        if path == "/api/notes":
            if n <= 0 or n > 2 * 1024 * 1024:
                self._send_json(413, {"ok": False, "error": "invalid size"})
                return
            raw = self.rfile.read(n).decode("utf-8", "replace")
            try:
                write_notes(raw)
                self._send_json(200, {"ok": True})
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if path == "/api/publish":
            raw = self.rfile.read(n).decode("utf-8", "replace") if n > 0 else "{}"
            try:
                payload = json.loads(raw)
            except Exception:
                payload = {}
            message = payload.get("message", "碎片更新")
            push = bool(payload.get("push", False))
            result = do_publish(message, push)
            self._send_json(200, result)
            return

        self._send(404, "Not Found")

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
