<#
.SYNOPSIS
    Codex Switch Studio 跨版本命令行入口（兼容 Windows PowerShell 5.1 与 PowerShell 7）
.EXAMPLE
    .\codex-switch.ps1 status
    .\codex-switch.ps1 official -DryRun
    .\codex-switch.ps1 official
    .\codex-switch.ps1 relay -DryRun
    .\codex-switch.ps1 relay
    .\codex-switch.ps1 ui
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('ui', 'status', 'official', 'relay', 'snapshot', 'snapshots', 'rollback', 'probe')]
    [string]$Action = 'ui',

    [Parameter(Position = 1)]
    [string]$SnapshotId = '',

    [switch]$DryRun,
    [switch]$FreshLogin,
    [switch]$NoRestart,
    [switch]$Pin,
    [switch]$Json,
    [string]$Slot = '',
    [string]$Note = '',
    [string]$CodexDir = '',
    [string]$VaultDir = ''
)

$ErrorActionPreference = 'Stop'
$StudioDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$CliPy = Join-Path $StudioDir 'cli.py'
$ServerPy = Join-Path $StudioDir 'server.py'

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error '未检测到 python 命令，请确认 Python 3.11+ 已加入 PATH。'
    exit 1
}

if ($Action -eq 'ui') {
    if ($DryRun) {
        Write-Host "[DryRun] 将启动桌面控制台: $ServerPy"
        exit 0
    }
    $pyw = Get-Command pythonw -ErrorAction SilentlyContinue
    if ($pyw) {
        Start-Process -FilePath $pyw.Source -ArgumentList "`"$ServerPy`"" -WorkingDirectory $StudioDir
    } else {
        Start-Process -FilePath 'python' -ArgumentList "`"$ServerPy`"" -WorkingDirectory $StudioDir -WindowStyle Hidden
    }
    Write-Host '已启动 Codex Switch Studio 桌面控制台。'
    exit 0
}

$pyArgs = @($CliPy)
if ($Json) { $pyArgs += '--json' }
if ($CodexDir) { $pyArgs += @('--codex-dir', $CodexDir) }
if ($VaultDir) { $pyArgs += @('--vault-dir', $VaultDir) }

switch ($Action) {
    'status' {
        $pyArgs += 'status'
    }
    'official' {
        if ($DryRun) { $pyArgs += @('plan', 'official') } else { $pyArgs += @('switch', 'official') }
        if ($Slot) { $pyArgs += @('--slot', $Slot) }
        if ($FreshLogin) { $pyArgs += '--fresh-login' }
        if ((-not $DryRun) -and $NoRestart) { $pyArgs += '--no-restart' }
        if ((-not $DryRun) -and $Note) { $pyArgs += @('--note', $Note) }
    }
    'relay' {
        if ($DryRun) { $pyArgs += @('plan', 'relay') } else { $pyArgs += @('switch', 'relay') }
        if ($Slot) { $pyArgs += @('--slot', $Slot) }
        if ((-not $DryRun) -and $NoRestart) { $pyArgs += '--no-restart' }
        if ((-not $DryRun) -and $Note) { $pyArgs += @('--note', $Note) }
    }
    'snapshot' {
        if ($DryRun) {
            Write-Host '[DryRun] 将拍摄当前 config.toml 与 auth.json 的安全快照（未实际写入）。'
            exit 0
        }
        $pyArgs += 'snapshot'
        if ($Note) { $pyArgs += @('--note', $Note) }
        if ($Pin) { $pyArgs += '--pin' }
    }
    'snapshots' {
        $pyArgs += 'snapshots'
    }
    'rollback' {
        if (-not $SnapshotId) {
            Write-Error '回滚必须提供快照 ID，例如：.\codex-switch.ps1 rollback <SnapshotId>'
            exit 1
        }
        if ($DryRun) {
            Write-Host "[DryRun] 将把 ~/.codex 回滚至快照: $SnapshotId（未实际写入）。"
            exit 0
        }
        $pyArgs += @('rollback', $SnapshotId)
        if ($NoRestart) { $pyArgs += '--no-restart' }
    }
    'probe' {
        $pyArgs += 'probe'
    }
}

& python @pyArgs
exit $LASTEXITCODE