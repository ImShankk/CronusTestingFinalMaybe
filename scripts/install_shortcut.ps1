# Put a "Chronos" shortcut on the Desktop (the real one: OneDrive can move it).
# It starts Chronos with no console window, in this folder, with its icon.
#   powershell -ExecutionPolicy Bypass -File scripts\install_shortcut.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $env:USERPROFILE ".chronos\venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { throw "Chronos's Python isn't installed yet ($pythonw). Run setup.bat first." }
$desktop = [Environment]::GetFolderPath("Desktop")
$link = Join-Path $desktop "Chronos.lnk"
$shell = New-Object -ComObject WScript.Shell
$s = $shell.CreateShortcut($link)
$s.TargetPath = $pythonw
$s.Arguments = "-m chronos talk --app"
$s.WorkingDirectory = $root
$s.IconLocation = (Join-Path $root "face\chronos.ico") + ",0"
$s.Description = "Chronos: your personal AI"
$s.WindowStyle = 7
$s.Save()
Write-Output "Shortcut: $link"
Write-Output "Starts:   $pythonw -m chronos talk --app  (in $root)"
