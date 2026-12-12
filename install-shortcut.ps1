<#
  Zgent desktop shortcut installer.

  Usage:
    powershell -NoProfile -ExecutionPolicy Bypass -File install-shortcut.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File install-shortcut.ps1 -Mode Uninstall

  Creates a shortcut on the Desktop and in the Start Menu, using the exe icon.
  -Target / -DesktopDir / -ProgramsDir override the defaults.

  NOTE: this script is deliberately ASCII-only. Windows PowerShell 5.1 reads
  .ps1 files as ANSI unless they carry a BOM, so any non-ASCII literal here
  would be mangled on a Chinese locale. Localized messages live in
  install_windows.py (Python handles UTF-8 correctly).
#>
param(
    [string]$Target = "",
    [string]$Mode = "Install",
    [string]$DesktopDir = "",
    [string]$ProgramsDir = "",
    [string]$Icon = ""
)

$ErrorActionPreference = "Stop"
$AppName = "Zgent"

# PowerShell 5.1 defaults to the console codepage; force UTF-8 so the parent
# process can decode the output reliably.
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

function Get-ShortcutDirs {
    $desktop = if ($DesktopDir) { $DesktopDir } else { [Environment]::GetFolderPath("Desktop") }
    $programs = if ($ProgramsDir) { $ProgramsDir } else { [Environment]::GetFolderPath("Programs") }
    return @($desktop, $programs)
}

if (-not $Target) {
    $here = Split-Path -Parent $MyInvocation.MyCommand.Path
    $Target = Join-Path $here "$AppName.exe"
}

if ($Mode -eq "Uninstall") {
    foreach ($dir in Get-ShortcutDirs) {
        $link = Join-Path $dir "$AppName.lnk"
        if (Test-Path -LiteralPath $link) {
            Remove-Item -LiteralPath $link -Force
            Write-Output "removed: $link"
        }
    }
    exit 0
}

if (-not (Test-Path -LiteralPath $Target)) {
    Write-Error "target not found: $Target"
    exit 1
}
$targetPath = (Resolve-Path -LiteralPath $Target).Path
$workDir = Split-Path -Parent $targetPath

# 图标优先取 exe 同目录的 Zgent.ico：换图标只要替换这个文件并重跑本脚本，
# 不必重新打包 exe。没有它才退回 exe 内嵌图标。
$iconPath = $targetPath
if ($Icon -and (Test-Path -LiteralPath $Icon)) {
    $iconPath = (Resolve-Path -LiteralPath $Icon).Path
} else {
    $sibling = Join-Path $workDir "$AppName.ico"
    if (Test-Path -LiteralPath $sibling) {
        $iconPath = (Resolve-Path -LiteralPath $sibling).Path
    }
}

$shell = New-Object -ComObject WScript.Shell
foreach ($dir in Get-ShortcutDirs) {
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $link = Join-Path $dir "$AppName.lnk"
    $shortcut = $shell.CreateShortcut($link)
    $shortcut.TargetPath = $targetPath
    $shortcut.WorkingDirectory = $workDir
    $shortcut.IconLocation = "$iconPath,0"
    $shortcut.Description = "Zgent - Agent Harness"
    $shortcut.WindowStyle = 1
    $shortcut.Save()
    Write-Output "created: $link"
    Write-Output "  icon: $iconPath"
}
