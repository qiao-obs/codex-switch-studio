"""Safe process detection, graceful stop, file-lock wait, and MSIX Appx relaunch for OpenAI Codex Desktop."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_APPX_AUMID = r"OpenAI.Codex_2p2nqsd0c76g0!App"
_CREATE_NO_WINDOW = 0x08000000


def _run_ps(script: str, timeout: int = 12) -> subprocess.CompletedProcess:
    exe = "pwsh" if _which("pwsh") else "powershell"
    return subprocess.run(
        [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )


def _which(name: str) -> bool:
    for p in os.environ.get("PATH", "").split(os.pathsep):
        cand = Path(p) / f"{name}.exe"
        if cand.exists():
            return True
    return False


class ProcessManager:
    """Manages OpenAI.Codex Desktop processes strictly without touching unrelated apps."""

    def __init__(self, dry_mock: bool = False) -> None:
        self.dry_mock = dry_mock

    def list_codex_processes(self) -> List[Dict[str, Any]]:
        if self.dry_mock:
            return []
        script = r"""
$procs = Get-CimInstance Win32_Process -Filter "Name='ChatGPT.exe' OR Name='codex.exe' OR Name='codex-computer-use-swift.exe' OR Name='codex-computer-use.exe'" -ErrorAction SilentlyContinue |
  Where-Object {
    $_.ExecutablePath -and (
      $_.ExecutablePath -like '*OpenAI.Codex*' -or
      $_.Name -like 'codex*'
    )
  } |
  Select-Object ProcessId, Name, ExecutablePath, WorkingSetSize, CreationDate
if ($null -eq $procs) { '[]' } else { @($procs) | ConvertTo-Json -Compress }
"""
        try:
            cp = _run_ps(script, timeout=8)
            raw = (cp.stdout or "").strip()
            if not raw:
                return []
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                parsed = [parsed]
            out: List[Dict[str, Any]] = []
            for p in parsed:
                ws = int(p.get("WorkingSetSize") or 0)
                out.append(
                    {
                        "pid": int(p.get("ProcessId", 0)),
                        "name": str(p.get("Name", "")),
                        "path": str(p.get("ExecutablePath", "")),
                        "memory_mb": round(ws / (1024 * 1024), 1),
                    }
                )
            return out
        except Exception:
            return []

    def resolve_appx_info(self) -> Dict[str, Any]:
        if self.dry_mock:
            return {"installed": True, "version": "mock", "aumid": DEFAULT_APPX_AUMID, "codex_cli": None}
        script = r"""
$pkg = Get-AppxPackage -Name 'OpenAI.Codex' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($null -eq $pkg) {
  @{ installed = $false; version = $null; aumid = $null; codex_cli = $null } | ConvertTo-Json -Compress
} else {
  $cli = Join-Path $pkg.InstallLocation 'app\resources\codex.exe'
  @{
    installed = $true
    version = $pkg.Version.ToString()
    aumid = ($pkg.PackageFamilyName + '!App')
    install_location = $pkg.InstallLocation
    codex_cli = $(if (Test-Path $cli) { $cli } else { $null })
  } | ConvertTo-Json -Compress
}
"""
        try:
            cp = _run_ps(script, timeout=8)
            raw = (cp.stdout or "").strip()
            if raw:
                return json.loads(raw)
        except Exception:
            pass
        return {"installed": False, "version": None, "aumid": DEFAULT_APPX_AUMID, "codex_cli": None}

    def stop_codex_desktop(self, wait_files: Optional[List[Path]] = None) -> Dict[str, Any]:
        """Gracefully close OpenAI.Codex GUI windows, terminate stragglers, and verify file locks released."""
        if self.dry_mock:
            return {"stopped_count": 0, "remaining": [], "locks_clear": True}

        before = self.list_codex_processes()
        if not before:
            return {"stopped_count": 0, "remaining": [], "locks_clear": True}

        pids = [str(p["pid"]) for p in before if p.get("pid")]
        pid_list_expr = ",".join(pids)
        script = f"""
$targetPids = @({pid_list_expr})
foreach ($id in $targetPids) {{
  try {{
    $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($proc -and $proc.MainWindowHandle -ne 0) {{
      $null = $proc.CloseMainWindow()
    }}
  }} catch {{}}
}}
Start-Sleep -Milliseconds 1200
foreach ($id in $targetPids) {{
  try {{
    $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($proc) {{ Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }}
  }} catch {{}}
}}
"""
        _run_ps(script, timeout=12)

        # Poll until no OpenAI.Codex processes remain (up to 4s)
        deadline = time.monotonic() + 4.0
        remaining = self.list_codex_processes()
        while remaining and time.monotonic() < deadline:
            time.sleep(0.25)
            remaining = self.list_codex_processes()

        # Check file handles are unlocked
        locks_clear = True
        if wait_files:
            lock_deadline = time.monotonic() + 3.0
            while time.monotonic() < lock_deadline:
                if all(self._is_file_unlocked(f) for f in wait_files):
                    locks_clear = True
                    break
                locks_clear = False
                time.sleep(0.2)

        return {
            "stopped_count": len(before),
            "remaining": remaining,
            "locks_clear": locks_clear,
        }

    @staticmethod
    def _is_file_unlocked(path: Path) -> bool:
        if not path.exists():
            return True
        try:
            with open(path, "r+b"):
                return True
        except OSError:
            return False

    def launch_codex_desktop(self) -> Dict[str, Any]:
        """Launch OpenAI Codex Desktop cleanly via MSIX shell:AppsFolder AUMID if installed."""
        if self.dry_mock:
            return {"launched": True, "aumid": DEFAULT_APPX_AUMID, "processes_after": []}
        info = self.resolve_appx_info()
        if not info.get("installed"):
            return {
                "launched": False,
                "aumid": None,
                "processes_after": [],
                "note": "未检测到 Microsoft Store 版 Codex 桌面端（若你使用命令行 codex 或 IDE 插件，配置已生效，重新打开终端或重载窗口即可）",
            }
        aumid = info.get("aumid") or DEFAULT_APPX_AUMID
        subprocess.Popen(
            ["explorer.exe", f"shell:AppsFolder\\{aumid}"],
            creationflags=_CREATE_NO_WINDOW,
        )
        # Brief wait so UI can observe spawned process count
        deadline = time.monotonic() + 4.5
        procs: List[Dict[str, Any]] = []
        while time.monotonic() < deadline:
            procs = self.list_codex_processes()
            if procs:
                break
            time.sleep(0.35)
        return {"launched": True, "aumid": aumid, "processes_after": procs}

    def launch_cli_oauth_login(self) -> Dict[str, Any]:
        """Open a clean interactive terminal running `codex login` for browser OAuth."""
        info = self.resolve_appx_info()
        cli = info.get("codex_cli")
        if not cli or not Path(cli).exists():
            # Fallback to globally installed `codex` CLI on PATH (e.g. npm @openai/codex)
            import shutil

            cli = shutil.which("codex")
        if not cli:
            return {"started": False, "error": "未找到内置或全局 codex 命令，请直接打开 Codex 桌面端登录官方账号"}
        shell = "pwsh.exe" if _which("pwsh") else "powershell.exe"
        cmd = f"& '{cli}' login"
        subprocess.Popen(
            [shell, "-NoExit", "-NoLogo", "-Command", cmd],
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )
        return {"started": True, "cli": cli}

    @staticmethod
    def open_path_in_explorer(path: Path) -> bool:
        if not path.exists():
            return False
        if path.is_file():
            subprocess.Popen(["explorer.exe", f"/select,{str(path)}"])
        else:
            subprocess.Popen(["explorer.exe", str(path)])
        return True

    @staticmethod
    def open_file_default(path: Path) -> bool:
        if not path.exists():
            return False
        os.startfile(str(path))  # type: ignore[attr-defined]
        return True
