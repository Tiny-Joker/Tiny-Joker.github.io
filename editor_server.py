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
import re
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
NOTES = os.path.join(BASE, "assets", "data", "notes.md")
EDITOR = os.path.join(BASE, "editor.html")
POSTS_JSON = os.path.join(BASE, "assets", "data", "posts.json")
POSTS_DIR = os.path.join(BASE, "assets", "markdown", "posts")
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


def load_posts():
    """读取 posts.json，返回文章数组。"""
    if not os.path.exists(POSTS_JSON):
        return []
    with io.open(POSTS_JSON, "r", encoding="utf-8") as f:
        return json.load(f)


def save_posts(posts):
    os.makedirs(os.path.dirname(POSTS_JSON), exist_ok=True)
    text = json.dumps(posts, ensure_ascii=False, indent=4)
    # 把多行的纯字符串数组折叠成单行，保持与原 posts.json 一致，避免无意义 diff
    text = re.sub(
        r'\[\s+("(?:[^"\\]|\\.)*")(?:\s*,\s*"(?:[^"\\]|\\.)*")*\s*\]',
        _inline_array,
        text,
        flags=re.DOTALL,
    )
    with io.open(POSTS_JSON, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.write("\n")


def _inline_array(match):
    """把多行字符串数组折叠成单行，re.sub 的替换函数，入参是 Match。"""
    arr_text = match.group(0)
    if "\n" not in arr_text:
        return arr_text  # 已经是单行，不动
    items = re.findall(r'"(?:[^"\\]|\\.)*"', arr_text)
    if not items:
        return arr_text
    return "[" + ", ".join(items) + "]"


def _slugify(title, date):
    """由标题生成文件名用的 slug，中文保留、其余转下划线。"""
    slug = re.sub(r"[^\w\u4e00-\u9fa5]+", "_", (title or "").strip(), flags=re.UNICODE).strip("_")
    return (slug or "untitled")[:60]


def read_post_body(file_rel):
    if not file_rel or not os.path.isabs(file_rel):
        return ""
    if not os.path.exists(file_rel):
        return ""
    with io.open(file_rel, "r", encoding="utf-8") as f:
        return f.read()


def write_post_body(file_rel, body):
    os.makedirs(os.path.dirname(file_rel), exist_ok=True)
    with io.open(file_rel, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)


def delete_post_body(file_rel):
    if file_rel and os.path.isabs(file_rel) and os.path.exists(file_rel):
        os.remove(file_rel)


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


def _shutdown_after_delay(delay=0.5):
    """给客户端留出读完响应的时间，然后整个进程退出（连同监听端口一起）。"""
    time.sleep(delay)
    # os._exit 直接结束进程，不跑 finally/atexit，能确保 python 被关、端口释放
    os._exit(0)


class Handler(BaseHTTPRequestHandler):
    def _apply_post(self, payload):
        """处理文章的增 / 改 / 删。payload: {action, title, date, excerpt, tags, body}"""
        action = payload.get("action")
        try:
            posts = load_posts()
        except Exception as e:
            return {"ok": False, "msg": "读取 posts.json 失败：%s" % e}

        # 新增：生成文件名 date-slug.md，写正文，插入索引（新的放最前）
        if action == "create":
            title = (payload.get("title") or "").strip()
            date = (payload.get("date") or "").strip()
            body = (payload.get("body") or "").strip()
            if not title or not body:
                return {"ok": False, "msg": "标题和正文不能为空"}
            slug = _slugify(title, date)
            file_rel = os.path.join(POSTS_DIR, "%s-%s.md" % (date, slug))
            # 同名则加序号，避免覆盖
            counter = 2
            while os.path.exists(file_rel):
                file_rel = os.path.join(POSTS_DIR, "%s-%s_%d.md" % (date, slug, counter))
                counter += 1
            write_post_body(file_rel, body)
            entry = {
                "title": title,
                "date": date,
                "file": "./assets/markdown/posts/" + os.path.basename(file_rel),
                "excerpt": (payload.get("excerpt") or body[:80]).strip(),
                "tags": payload.get("tags") or [],
            }
            posts.insert(0, entry)
            save_posts(posts)
            return {"ok": True, "msg": "已新增文章，写入 " + os.path.basename(file_rel)}

        # 更新 / 删除：按索引里记录的文件路径定位
        idx = payload.get("index")
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            return {"ok": False, "msg": "缺少有效的文章索引"}
        if idx < 0 or idx >= len(posts):
            return {"ok": False, "msg": "文章索引越界"}
        target = posts[idx]
        file_rel = os.path.join(BASE, (target.get("file") or "").lstrip("./"))

        if action == "update":
            title = (payload.get("title") or target.get("title") or "").strip()
            body = (payload.get("body") or "").strip()
            if not title or not body:
                return {"ok": False, "msg": "标题和正文不能为空"}
            if os.path.exists(file_rel):
                write_post_body(file_rel, body)
            target["title"] = title
            if payload.get("date"):
                target["date"] = payload["date"]
            if payload.get("excerpt") is not None:
                target["excerpt"] = payload["excerpt"].strip()
            if payload.get("tags") is not None:
                target["tags"] = payload["tags"]
            save_posts(posts)
            return {"ok": True, "msg": "已更新文章"}

        if action == "delete":
            delete_post_body(file_rel)
            posts.pop(idx)
            save_posts(posts)
            return {"ok": True, "msg": "已删除文章"}

        return {"ok": False, "msg": "未知操作：%s" % action}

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
        elif path == "/api/posts":
            self._send_json(200, {"ok": True, "posts": load_posts()})
        elif path.startswith("/assets/markdown/posts/") and path.endswith(".md"):
            # 放行文章正文，供前端编辑时回显。限制在 posts 目录内，防目录穿越
            rel = path.lstrip("/").replace("/", os.sep)
            full = os.path.normpath(os.path.join(BASE, rel))
            inside = full.startswith(os.path.normpath(POSTS_DIR) + os.sep)
            if inside and os.path.isfile(full):
                with io.open(full, "r", encoding="utf-8") as f:
                    self._send(200, f.read(), "text/markdown; charset=utf-8")
            else:
                self._send(404, "Not Found")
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

        if path == "/api/posts":
            raw = self.rfile.read(n).decode("utf-8", "replace") if n > 0 else "{}"
            try:
                payload = json.loads(raw)
            except Exception:
                payload = {}
            result = self._apply_post(payload)
            self._send_json(200, result)
            return

        if path == "/api/shutdown":
            self._send_json(200, {"ok": True, "msg": "服务正在停止…"})
            # 先响应再退出；新线程里延时杀进程，避免阻塞当前连接
            threading.Thread(target=_shutdown_after_delay, daemon=True).start()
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
