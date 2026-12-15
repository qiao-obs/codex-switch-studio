"""Read-only diagnostics: SQLite session bucket radar, model catalog, proxy & endpoint latency probes, disk telemetry."""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import json
import os
import sqlite3
import ssl
import time
import urllib.error
import urllib.request
import winreg
from pathlib import Path
from typing import Any, Dict, List, Optional


def get_windows_proxy_info() -> Dict[str, Any]:
    """Read Windows system proxy configuration from HKCU Internet Settings."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            try:
                enabled_val, _ = winreg.QueryValueEx(key, "ProxyEnable")
                enabled = bool(enabled_val)
            except FileNotFoundError:
                enabled = False
            try:
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
            except FileNotFoundError:
                server = ""
            try:
                override, _ = winreg.QueryValueEx(key, "ProxyOverride")
            except FileNotFoundError:
                override = ""
    except Exception:
        enabled = False
        server = ""
        override = ""

    env_https = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    env_http = os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or ""

    effective_proxy = None
    if enabled and server:
        # Handle "http=127.0.0.1:7890;https=127.0.0.1:7890" or plain "127.0.0.1:7890"
        if "=" in server:
            parts = dict(item.split("=", 1) for item in server.split(";") if "=" in item)
            p = parts.get("https") or parts.get("http") or ""
        else:
            p = server.strip()
        if p and not p.startswith(("http://", "https://", "socks")):
            p = f"http://{p}"
        effective_proxy = p or None
    elif env_https or env_http:
        effective_proxy = env_https or env_http

    return {
        "system_proxy_enabled": enabled,
        "system_proxy_server": server,
        "system_proxy_override": override,
        "env_proxy": env_https or env_http or None,
        "effective_proxy": effective_proxy,
    }


def _probe_url(
    label: str,
    url: str,
    proxy_url: Optional[str],
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    handlers: List[Any] = []
    if proxy_url:
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    ctx = ssl.create_default_context()
    handlers.append(urllib.request.HTTPSHandler(context=ctx))
    opener = urllib.request.build_opener(*handlers)

    req_headers = {"User-Agent": "CodexSwitchStudio/1.0", "Connection": "close"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")

    try:
        with opener.open(req, timeout=timeout) as resp:
            ms = round((time.perf_counter() - t0) * 1000)
            return {
                "label": label,
                "url": url,
                "reachable": True,
                "status_code": resp.status,
                "latency_ms": ms,
                "via_proxy": bool(proxy_url),
                "note": "连通正常",
            }
    except urllib.error.HTTPError as err:
        ms = round((time.perf_counter() - t0) * 1000)
        # 401/403/404/405 still proves TLS + endpoint reachability!
        reachable = err.code in (400, 401, 403, 404, 405, 429)
        note = (
            f"端点可达 (HTTP {err.code}，正常鉴权响应)"
            if err.code in (401, 403)
            else f"端点可达 (HTTP {err.code})"
            if reachable
            else f"服务端返回 HTTP {err.code}"
        )
        return {
            "label": label,
            "url": url,
            "reachable": reachable,
            "status_code": err.code,
            "latency_ms": ms,
            "via_proxy": bool(proxy_url),
            "note": note,
        }
    except Exception as exc:
        ms = round((time.perf_counter() - t0) * 1000)
        return {
            "label": label,
            "url": url,
            "reachable": False,
            "status_code": None,
            "latency_ms": ms,
            "via_proxy": bool(proxy_url),
            "note": f"不可达: {type(exc).__name__}: {str(exc)[:110]}",
        }


def run_network_health_probe(
    relay_base_url: Optional[str] = None,
    relay_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Probe relay & official OpenAI endpoints in parallel honoring system proxy."""
    proxy_info = get_windows_proxy_info()
    proxy_url = proxy_info["effective_proxy"]

    tasks = [
        ("OpenAI 官方 API", "https://api.openai.com/v1/models", proxy_url, None),
        ("ChatGPT 官方登录入口", "https://auth.openai.com/", proxy_url, None),
        ("ChatGPT 网页服务", "https://chatgpt.com/", proxy_url, None),
    ]
    if relay_base_url:
        base = relay_base_url.rstrip("/")
        models_url = f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"
        relay_headers = {"Authorization": f"Bearer {relay_token}"} if relay_token else None
        tasks.insert(0, ("当前中转站接口", models_url, proxy_url, relay_headers))

    results: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futs = [pool.submit(_probe_url, label, url, px, hdr) for label, url, px, hdr in tasks]
        for fut in futs:
            results.append(fut.result())

    return {
        "proxy": proxy_info,
        "checked_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "probes": results,
    }


def inspect_session_buckets(codex_dir: Path) -> Dict[str, Any]:
    """Read-only inspection of ~/.codex/state_5.sqlite thread buckets by model_provider."""
    db_path = codex_dir / "state_5.sqlite"
    if not db_path.exists():
        return {"available": False, "buckets": [], "total_threads": 0, "recent_threads": []}

    uri = f"file:{db_path.as_posix()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT COALESCE(model_provider, '(default)'), COUNT(*), COALESCE(SUM(tokens_used), 0) "
            "FROM threads GROUP BY model_provider ORDER BY COUNT(*) DESC"
        ).fetchall()
        buckets = [
            {
                "provider": str(r[0]),
                "count": int(r[1]),
                "tokens_used": int(r[2] or 0),
                "is_official": str(r[0]) in ("openai", "(default)", ""),
            }
            for r in rows
        ]
        total = sum(b["count"] for b in buckets)

        recent_rows = cur.execute(
            "SELECT id, COALESCE(title, '(无标题)'), COALESCE(model_provider, 'openai'), "
            "updated_at, COALESCE(tokens_used, 0), COALESCE(cwd, '') "
            "FROM threads ORDER BY updated_at DESC LIMIT 10"
        ).fetchall()
        recent = []
        for r in recent_rows:
            upd = r[3]
            if isinstance(upd, (int, float)):
                # handle seconds or milliseconds
                ts = upd / 1000.0 if upd > 1e12 else upd
                upd_str = dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
            else:
                upd_str = str(upd or "")
            recent.append(
                {
                    "id": str(r[0]),
                    "title": str(r[1])[:90],
                    "provider": str(r[2]),
                    "updated_at": upd_str,
                    "tokens_used": int(r[4] or 0),
                    "cwd": str(r[5]),
                }
            )
        conn.close()
        return {
            "available": True,
            "db_path": str(db_path),
            "total_threads": total,
            "buckets": buckets,
            "recent_threads": recent,
        }
    except Exception as exc:
        return {
            "available": False,
            "error": str(exc),
            "buckets": [],
            "total_threads": 0,
            "recent_threads": [],
        }


def inspect_model_catalog(codex_dir: Path, catalog_rel: Optional[str]) -> Dict[str, Any]:
    """Read custom model catalog json referenced by config.toml."""
    if not catalog_rel:
        return {"configured": False, "exists": False, "path": None, "models": []}
    cand = Path(catalog_rel)
    display_path = f"~/.codex/{catalog_rel}" if not cand.is_absolute() else str(cand)
    if not cand.is_absolute():
        cand = codex_dir / catalog_rel
    if not cand.exists():
        return {"configured": True, "exists": False, "path": display_path, "models": []}
    try:
        data = json.loads(cand.read_text(encoding="utf-8-sig"))
        raw_models = data.get("models", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        models = []
        for m in raw_models:
            if not isinstance(m, dict):
                continue
            models.append(
                {
                    "slug": m.get("slug") or m.get("id") or "unknown",
                    "display_name": m.get("display_name") or m.get("name") or m.get("slug") or "",
                    "description": m.get("description") or "",
                    "context_window": m.get("context_window"),
                    "default_reasoning_level": m.get("default_reasoning_level"),
                }
            )
        return {"configured": True, "exists": True, "path": display_path, "models": models}
    except Exception as exc:
        return {"configured": True, "exists": True, "path": display_path, "models": [], "error": str(exc)}


def inspect_codex_storage(codex_dir: Path, time_budget_sec: float = 1.8) -> Dict[str, Any]:
    """Compute lightweight disk footprint breakdown of ~/.codex using fast os.scandir with strict time budget."""
    if not codex_dir.exists():
        return {"exists": False, "total_mb": 0.0, "top_items": [], "partial": False}

    deadline = time.monotonic() + time_budget_sec
    partial = False

    def _fast_dir_size(path: str, depth: int = 0) -> int:
        nonlocal partial
        if depth > 6 or time.monotonic() > deadline:
            partial = True
            return 0
        total = 0
        try:
            with os.scandir(path) as it:
                for entry in it:
                    if time.monotonic() > deadline:
                        partial = True
                        break
                    try:
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False):
                            total += _fast_dir_size(entry.path, depth + 1)
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    items: List[Dict[str, Any]] = []
    total_bytes = 0
    try:
        with os.scandir(str(codex_dir)) as it:
            for entry in it:
                size = 0
                is_dir = False
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                    if is_dir:
                        size = _fast_dir_size(entry.path, 0)
                    else:
                        size = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    pass
                total_bytes += size
                items.append(
                    {
                        "name": entry.name,
                        "is_dir": is_dir,
                        "size_mb": round(size / (1024 * 1024), 2),
                    }
                )
    except OSError:
        pass
    items.sort(key=lambda x: x["size_mb"], reverse=True)
    return {
        "exists": True,
        "path": str(codex_dir),
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "top_items": items[:8],
        "partial": partial,
    }
