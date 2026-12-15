"""Local-only authenticated HTTP server & native Edge WebApp launcher for Codex Switch Studio."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

STUDIO_DIR = Path(__file__).resolve().parent
WEB_DIR = STUDIO_DIR / "web"
RUNTIME_FILE = STUDIO_DIR / ".runtime.json"
EDGE_PROFILE_DIR = STUDIO_DIR / ".edge-app-profile"

if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))

from core.config_surgeon import SurgicalIntegrityError
from core.engine import CodexSwitchEngine


def find_app_browser() -> Optional[Path]:
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / r"Microsoft\Edge\Application\msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / r"Microsoft\Edge\Application\msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / r"Google\Chrome\Application\chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / r"Google\Chrome\Application\chrome.exe",
    ]
    for cand in candidates:
        if cand.exists():
            return cand
    for name in ("msedge", "chrome"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def launch_desktop_window(url: str) -> bool:
    browser = find_app_browser()
    if browser:
        EDGE_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        args = [
            str(browser),
            f"--app={url}",
            f"--user-data-dir={str(EDGE_PROFILE_DIR)}",
            "--window-size=1280,860",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
        ]
        subprocess.Popen(args, creationflags=0x08000000)
        return True
    webbrowser.open(url)
    return False


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            SYNCHRONIZE = 0x00100000
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def try_reuse_running_instance() -> Optional[str]:
    """If an existing healthy Codex Switch Studio server is running, return its launch URL."""
    if not RUNTIME_FILE.exists():
        return None
    try:
        info = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
        pid = int(info.get("pid", 0))
        port = int(info.get("port", 0))
        token = str(info.get("token", ""))
        if not port or not token or not _is_pid_running(pid):
            try:
                RUNTIME_FILE.unlink()
            except OSError:
                pass
            return None
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/ping",
            headers={"X-Switch-Token": token},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=0.5) as resp:
            if resp.status == 200:
                return f"http://127.0.0.1:{port}/?token={urllib.parse.quote(token)}"
    except Exception:
        pass
    return None


class StudioServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        engine: CodexSwitchEngine,
        session_token: str,
        auto_shutdown: bool = True,
    ) -> None:
        super().__init__(server_address, StudioRequestHandler)
        self.engine = engine
        self.session_token = session_token
        self.auto_shutdown = auto_shutdown
        self.started_at = time.monotonic()
        self.last_heartbeat = 0.0
        self.seen_heartbeat = False
        self.lock = threading.Lock()


class StudioRequestHandler(BaseHTTPRequestHandler):
    server: StudioServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        # Quiet clean server output unless debug env is set
        if os.environ.get("CODEX_SWITCH_DEBUG") == "1":
            super().log_message(format, *args)

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        if length > 2 * 1024 * 1024:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}

    def _require_token(self) -> bool:
        tok = self.headers.get("X-Switch-Token") or ""
        if not secrets.compare_digest(tok, self.server.session_token):
            self._send_json({"ok": False, "error": "无效的本地会话令牌"}, HTTPStatus.FORBIDDEN)
            return False
        return True

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        # Static web entry & assets
        if path in ("/", "/index.html"):
            q_tok = (qs.get("token") or [""])[0]
            if not secrets.compare_digest(q_tok, self.server.session_token):
                self._send_bytes(
                    "<h3>Codex Switch Studio 拒绝访问：缺少有效的本地会话令牌。请通过桌面启动器打开。</h3>".encode("utf-8"),
                    "text/html; charset=utf-8",
                    HTTPStatus.FORBIDDEN,
                )
                return
            html_path = WEB_DIR / "index.html"
            html = html_path.read_text(encoding="utf-8")
            html = html.replace("__SWITCH_SESSION_TOKEN__", self.server.session_token)
            self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8")
            return

        if path.startswith("/assets/"):
            rel = path.removeprefix("/assets/")
            if ".." in rel or "/" in rel or "\\" in rel:
                self._send_json({"ok": False, "error": "非法资源路径"}, HTTPStatus.BAD_REQUEST)
                return
            asset_path = WEB_DIR / rel
            if not asset_path.exists():
                asset_path = STUDIO_DIR / "assets" / rel
            if not asset_path.exists() or not asset_path.is_file():
                self._send_json({"ok": False, "error": "资源不存在"}, HTTPStatus.NOT_FOUND)
                return
            ext = asset_path.suffix.lower()
            ctype = {
                ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".svg": "image/svg+xml",
                ".ico": "image/x-icon",
                ".png": "image/png",
            }.get(ext, "application/octet-stream")
            self._send_bytes(asset_path.read_bytes(), ctype)
            return

        if path == "/favicon.ico":
            ico = STUDIO_DIR / "assets" / "app.ico"
            if ico.exists():
                self._send_bytes(ico.read_bytes(), "image/x-icon")
            else:
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
            return

        # Authenticated API GETs
        if not self._require_token():
            return

        try:
            if path == "/api/ping":
                self._send_json({"ok": True, "pid": os.getpid()})
                return
            if path == "/api/overview":
                self._send_json({"ok": True, "data": self.server.engine.get_overview()})
                return
            if path == "/api/diagnostics":
                net = (qs.get("network") or ["0"])[0] == "1"
                self._send_json({"ok": True, "data": self.server.engine.get_diagnostics(include_network=net)})
                return
            if path == "/api/snapshots/diff":
                snap_id = (qs.get("id") or [""])[0]
                if not snap_id:
                    self._send_json({"ok": False, "error": "缺少快照 ID"}, HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "data": self.server.engine.diff_snapshot_with_live(snap_id)})
                return
            self._send_json({"ok": False, "error": f"未知接口: {path}"}, HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if not self._require_token():
            return

        try:
            body = self._read_json_body()
            if path == "/api/heartbeat":
                self.server.last_heartbeat = time.monotonic()
                self.server.seen_heartbeat = True
                self._send_json({"ok": True})
                return

            if path == "/api/shutdown":
                self._send_json({"ok": True, "message": "控制台正在安全关闭"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            if path == "/api/plan":
                res = self.server.engine.plan_switch(
                    target_mode=str(body.get("target_mode", "")),
                    slot_id=body.get("slot_id") or None,
                    clear_official_auth=bool(body.get("clear_official_auth", False)),
                )
                self._send_json({"ok": True, "data": res})
                return

            if path == "/api/switch":
                with self.server.lock:
                    res = self.server.engine.execute_switch(
                        target_mode=str(body.get("target_mode", "")),
                        slot_id=body.get("slot_id") or None,
                        clear_official_auth=bool(body.get("clear_official_auth", False)),
                        restart_app=bool(body.get("restart_app", True)),
                        note=str(body.get("note", "")),
                    )
                self._send_json({"ok": True, "data": res})
                return

            if path == "/api/slots/capture":
                with self.server.lock:
                    meta = self.server.engine.capture_current_as_slot(
                        label=str(body.get("label", "")),
                        note=str(body.get("note", "")),
                        slot_id=body.get("slot_id") or None,
                    )
                self._send_json({"ok": True, "data": meta})
                return

            if path == "/api/slots/delete":
                with self.server.lock:
                    deleted = self.server.engine.vault.delete_slot(
                        mode=str(body.get("mode", "")),
                        slot_id=str(body.get("slot_id", "")),
                    )
                self._send_json({"ok": True, "deleted": deleted})
                return

            if path == "/api/snapshots/create":
                with self.server.lock:
                    snap = self.server.engine.create_manual_snapshot(
                        note=str(body.get("note", "")),
                        pinned=bool(body.get("pinned", False)),
                    )
                self._send_json({"ok": True, "data": snap})
                return

            if path == "/api/snapshots/pin":
                with self.server.lock:
                    snap = self.server.engine.vault.toggle_pin_snapshot(
                        snap_id=str(body.get("id", "")),
                        pinned=bool(body.get("pinned", True)),
                    )
                self._send_json({"ok": True, "data": snap})
                return

            if path == "/api/snapshots/rollback":
                with self.server.lock:
                    res = self.server.engine.rollback_snapshot(
                        snap_id=str(body.get("id", "")),
                        restart_app=bool(body.get("restart_app", True)),
                    )
                self._send_json({"ok": True, "data": res})
                return

            if path == "/api/process/stop":
                with self.server.lock:
                    res = self.server.engine.procs.stop_codex_desktop(
                        wait_files=[self.server.engine.config_path, self.server.engine.auth_path]
                    )
                self._send_json({"ok": True, "data": res})
                return

            if path == "/api/process/launch":
                with self.server.lock:
                    res = self.server.engine.procs.launch_codex_desktop()
                self._send_json({"ok": True, "data": res})
                return

            if path == "/api/process/restart":
                with self.server.lock:
                    stop_res = self.server.engine.procs.stop_codex_desktop(
                        wait_files=[self.server.engine.config_path, self.server.engine.auth_path]
                    )
                    launch_res = self.server.engine.procs.launch_codex_desktop()
                self._send_json({"ok": True, "data": {"stop": stop_res, "launch": launch_res}})
                return

            if path == "/api/process/cli-login":
                res = self.server.engine.procs.launch_cli_oauth_login()
                self._send_json({"ok": True, "data": res})
                return

            if path == "/api/reveal":
                res = self.server.engine.reveal_secret(
                    target=str(body.get("target", "")),
                    provider_id=body.get("provider_id") or None,
                )
                self._send_json({"ok": True, "data": res})
                return

            if path == "/api/system/open":
                what = str(body.get("what", ""))
                eng = self.server.engine
                mapping = {
                    "codex_dir": (eng.codex_dir, "explorer"),
                    "config_toml": (eng.config_path, "default"),
                    "config_select": (eng.config_path, "explorer"),
                    "vault_dir": (eng.vault_dir, "explorer"),
                    "studio_dir": (eng.studio_dir, "explorer"),
                }
                if what not in mapping:
                    self._send_json({"ok": False, "error": f"不支持的打开目标: {what}"}, HTTPStatus.BAD_REQUEST)
                    return
                target_path, how = mapping[what]
                ok = (
                    eng.procs.open_path_in_explorer(target_path)
                    if how == "explorer"
                    else eng.procs.open_file_default(target_path)
                )
                self._send_json({"ok": ok, "path": str(target_path)})
                return

            self._send_json({"ok": False, "error": f"未知接口: {path}"}, HTTPStatus.NOT_FOUND)
        except (ValueError, FileNotFoundError, SurgicalIntegrityError) as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)


def _start_heartbeat_watchdog(srv: StudioServer) -> None:
    def _watch() -> None:
        while True:
            time.sleep(3.0)
            now = time.monotonic()
            if srv.seen_heartbeat:
                if now - srv.last_heartbeat > 28.0:
                    srv.shutdown()
                    return
            else:
                if now - srv.started_at > 90.0:
                    srv.shutdown()
                    return

    threading.Thread(target=_watch, daemon=True).start()


def main() -> int:
    parser = argparse.ArgumentParser(description="Codex Switch Studio Local Console Server")
    parser.add_argument("--port", type=int, default=0, help="Bind port on 127.0.0.1 (0 = random ephemeral)")
    parser.add_argument("--no-browser", action="store_true", help="Run server only without opening app window")
    parser.add_argument("--no-auto-shutdown", action="store_true", help="Disable heartbeat auto-shutdown")
    parser.add_argument("--codex-dir", type=str, default=None, help="Override ~/.codex path (testing)")
    parser.add_argument("--vault-dir", type=str, default=None, help="Override vault path (testing)")
    parser.add_argument("--mock-processes", action="store_true", help="Mock process manager (testing)")
    args = parser.parse_args()

    # Reuse live instance when launched normally by user
    if not args.no_browser and not args.codex_dir and args.port == 0:
        existing_url = try_reuse_running_instance()
        if existing_url:
            launch_desktop_window(existing_url)
            return 0

    engine = CodexSwitchEngine(
        codex_dir=Path(args.codex_dir) if args.codex_dir else None,
        vault_dir=Path(args.vault_dir) if args.vault_dir else None,
        dry_mock_processes=args.mock_processes,
    )
    token = secrets.token_urlsafe(24)
    auto_shutdown = (not args.no_auto_shutdown) and (not args.no_browser)
    srv = StudioServer(("127.0.0.1", args.port), engine=engine, session_token=token, auto_shutdown=auto_shutdown)
    actual_port = srv.server_address[1]
    launch_url = f"http://127.0.0.1:{actual_port}/?token={urllib.parse.quote(token)}"

    if not args.codex_dir:
        try:
            RUNTIME_FILE.write_text(
                json.dumps({"pid": os.getpid(), "port": actual_port, "token": token}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    if auto_shutdown:
        _start_heartbeat_watchdog(srv)

    if args.no_browser:
        print(json.dumps({"url": launch_url, "port": actual_port, "token": token}, ensure_ascii=False), flush=True)
    else:
        launch_desktop_window(launch_url)

    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        if not args.codex_dir:
            try:
                if RUNTIME_FILE.exists():
                    info = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
                    if info.get("pid") == os.getpid():
                        RUNTIME_FILE.unlink()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
