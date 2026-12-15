<#
.SYNOPSIS
    为 Codex Switch Studio 创建（或卸载）桌面、开始菜单与本地目录快捷方式（兼容 PowerShell 5.1 与 7）
.EXAMPLE
    .\install-shortcut.ps1
    .\install-shortcut.ps1 -DryRun
    .\install-shortcut.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$StudioDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$VbsPath = Join-Path $StudioDir '启动_CodexSwitchStudio.vbs'
$IconPath = Join-Path $StudioDir 'assets\app.ico'
$ShortcutName = 'Codex Switch Studio.lnk'

$DesktopDir = [Environment]::GetFolderPath('Desktop')
$StartMenuDir = [Environment]::GetFolderPath('Programs')

$Targets = @(
    @{ Label = '桌面快捷方式'; Path = (Join-Path $DesktopDir $ShortcutName) },
    @{ Label = '开始菜单快捷方式'; Path = (Join-Path $StartMenuDir $ShortcutName) },
    @{ Label = '程序目录快捷方式'; Path = (Join-Path $StudioDir $ShortcutName) }
)

if ($Uninstall) {
    foreach ($t in $Targets) {
        if (Test-Path $t.Path) {
            if ($DryRun) {
                Write-Host "[DryRun] 将移除 $($t.Label): $($t.Path)"
            } else {
                Remove-Item -Path $t.Path -Force
                Write-Host "已移除 $($t.Label): $($t.Path)"
            }
        }
    }
    exit 0
}

if (-not (Test-Path $VbsPath)) {
    Write-Error "未找到启动器脚本: $VbsPath"
    exit 1
}

if (-not (Test-Path $IconPath)) {
    Write-Warning "未找到自定义图标 ($IconPath)，将使用默认系统图标。"
}

$ws = New-Object -ComObject WScript.Shell
foreach ($t in $Targets) {
    if ($DryRun) {
        Write-Host "[DryRun] 将创建 $($t.Label): $($t.Path) -> wscript.exe `"$VbsPath`""
        continue
    }
    $lnk = $ws.CreateShortcut($t.Path)
    $lnk.TargetPath = 'wscript.exe'
    $lnk.Arguments = "`"$VbsPath`""
    $lnk.WorkingDirectory = $StudioDir
    if (Test-Path $IconPath) {
        $lnk.IconLocation = "$IconPath,0"
    }
    $lnk.Description = 'Codex Switch Studio - 无损官方账号与中转站双模式控制台'
    $lnk.Save()
    Write-Host "✅ 已创建 $($t.Label): $($t.Path)"
}

if (-not $DryRun) {
    Write-Host ''
    Write-Host '🎉 快捷方式已全部就绪！现在可以直接双击桌面图标，或按 Win 键搜索「Codex Switch Studio」秒开。'
}