$ErrorActionPreference = "Stop"

$project = Split-Path -Parent $PSScriptRoot
$desktop = [Environment]::GetFolderPath("Desktop")
$launcher = Join-Path $project "launcher.vbs"
$icon = Join-Path $project "assets\nur.ico"
$appName = -join ([char[]](0x963F, 0x8BED, 0x9605, 0x8BFB, 0x53F0))
$shortcutPath = Join-Path $desktop ($appName + ".lnk")

if (-not (Test-Path -LiteralPath $launcher)) { throw "launcher.vbs was not found." }
if (-not (Test-Path -LiteralPath $icon)) { throw "assets\nur.ico was not found." }

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = Join-Path $env:WINDIR "System32\wscript.exe"
$shortcut.Arguments = '"' + $launcher + '"'
$shortcut.WorkingDirectory = $project
$shortcut.IconLocation = $icon + ",0"
$shortcut.Description = $appName
$shortcut.WindowStyle = 1
$shortcut.Save()

Write-Host "Desktop shortcut created." -ForegroundColor Green
