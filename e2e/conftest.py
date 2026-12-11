"""E2Eの土台: 一時DB・一時パスワードでサーバーを起動し、終了後に片付ける。

- バックエンド: 空きポートで uvicorn を起動する（種データも一時DBへ入れる）。
- フロントエンド: `npm run build` した dist を配信し、/api だけを
  バックエンドへ中継する小さなサーバーを空きポートで立てる。
- パスワードと秘密鍵は実行ごとに生成し、表示も保存もしない。
"""
from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

@dataclass
class AppServer:
    base_url: str
    email: str
    password: str = field(repr=False)  # 失敗時の出力にも出さない


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_healthy(url: str, proc: subprocess.Popen, log_path: Path, timeout: float = 30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(errors="replace")[-2000:] if log_path.exists() else ""
            raise RuntimeError(f"サーバーが起動前に終了しました:\n{tail}")
        try:
            with urllib.request.urlopen(url, timeout=2) as res:
                if res.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
    raise RuntimeError(f"サーバーが{timeout}秒以内に応答しませんでした: {url}")


class FrontHandler(SimpleHTTPRequestHandler):
    """dist の配信と /api の中継だけを行う。"""

    backend_url = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FRONTEND / "dist"), **kwargs)

    def log_message(self, *args):  # テスト出力を汚さない
        pass

    def do_GET(self):
        if self.path.startswith("/api/"):
            self._proxy()
        elif not (FRONTEND / "dist" / self.path.lstrip("/")).is_file() and "." not in self.path:
            self.path = "/index.html"  # SPAのフォールバック
            super().do_GET()
        else:
            super().do_GET()

    def do_POST(self):
        self._proxy()

    def do_PUT(self):
        self._proxy()

    def do_DELETE(self):
        self._proxy()

    def _proxy(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() in ("content-type", "authorization", "x-api-key", "cookie", "x-csrf-token")}
        req = urllib.request.Request(self.backend_url + self.path, data=body,
                                     headers=headers, method=self.command)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                status, payload = res.status, res.read()
                content_type = res.headers.get("Content-Type", "application/json")
                set_cookies = res.headers.get_all("Set-Cookie") or []
        except urllib.error.HTTPError as e:
            status, payload = e.code, e.read()
            content_type = e.headers.get("Content-Type", "application/json")
            set_cookies = e.headers.get_all("Set-Cookie") or []
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        for cookie in set_cookies:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture(scope="session")
def frontend_build():
    if not (FRONTEND / "node_modules").is_dir():
        pytest.fail("frontend/node_modules がありません。先に frontend で npm install してください。")
    build = subprocess.run(["npm", "run", "build"], cwd=FRONTEND,
                           capture_output=True, text=True)
    if build.returncode != 0:
        raise RuntimeError(f"フロントエンドのビルドに失敗しました:\n{build.stdout}\n{build.stderr}")
    yield


@pytest.fixture()
def app_server(frontend_build):
    if not (FRONTEND / "node_modules").is_dir():
        pytest.fail("frontend/node_modules がありません。先に frontend で npm install してください。")

    tmp = Path(tempfile.mkdtemp(prefix="banto-e2e-"))
    email = "e2e@example.com"
    password = secrets.token_urlsafe(18)
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{tmp / 'e2e.db'}",
        "BANTO_SECRET": secrets.token_urlsafe(32),
        "BANTO_DEMO_EMAIL": email,
        "BANTO_DEMO_PASSWORD": password,
    }
    backend_proc = None
    front_server = None
    try:
        # 種データを一時DBへ入れる。出力にはAPIキーが含まれるため表示しない。
        seed = subprocess.run([sys.executable, "-m", "app.seed"], cwd=BACKEND, env=env,
                              capture_output=True, text=True)
        if seed.returncode != 0:
            raise RuntimeError(f"種データ初期化に失敗しました:\n{seed.stderr}")

        # バックエンドを空きポートで起動する（競合したら別のポートで再試行）
        log_path = tmp / "backend.log"
        backend_url = ""
        for _ in range(3):
            port = free_port()
            with open(log_path, "ab") as log:
                backend_proc = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "app.main:app",
                     "--host", "127.0.0.1", "--port", str(port)],
                    cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                wait_healthy(f"http://127.0.0.1:{port}/api/health", backend_proc, log_path)
                backend_url = f"http://127.0.0.1:{port}"
                break
            except RuntimeError:
                if backend_proc.poll() is None:
                    backend_proc.kill()
                backend_proc = None
        if not backend_url:
            raise RuntimeError("バックエンドを起動できませんでした。")

        FrontHandler.backend_url = backend_url
        front_server = ThreadingHTTPServer(("127.0.0.1", 0), FrontHandler)
        thread = threading.Thread(target=front_server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{front_server.server_address[1]}"

        yield AppServer(base_url=base_url, email=email, password=password)
    finally:
        if front_server is not None:
            front_server.shutdown()
            front_server.server_close()
        if backend_proc is not None and backend_proc.poll() is None:
            backend_proc.terminate()
            try:
                backend_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                backend_proc.kill()
                backend_proc.wait(timeout=10)
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture()
def page(app_server):
    browser_name = os.environ.get("BANTO_E2E_BROWSER", "chromium")
    if browser_name not in ("chromium", "firefox", "webkit"):
        pytest.fail(f"未知のブラウザです: {browser_name}")
    with sync_playwright() as playwright:
        browser = getattr(playwright, browser_name).launch(headless=True)
        context = browser.new_context(base_url=app_server.base_url)
        page = context.new_page()
        page.set_default_timeout(10_000)
        yield page
        context.close()
        browser.close()
