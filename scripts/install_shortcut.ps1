# Put "Chronos" shortcuts on the Desktop (the real one: OneDrive can move it)
# and in the Start menu. They start the desktop app (tray, companion, full
# window) with no console window, in this folder, with its icon.
#   powershell -ExecutionPolicy Bypass -File scripts\install_shortcut.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $env:USERPROFILE ".chronos\venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { throw "Chronos's Python isn't installed yet ($pythonw). Run setup.bat first." }
$shell = New-Object -ComObject WScript.Shell
$places = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))
foreach ($dir in $places) {
  $link = Join-Path $dir "Chronos.lnk"
  $s = $shell.CreateShortcut($link)
  $s.TargetPath = $pythonw
  $s.Arguments = "-m chronos desktop"
  $s.WorkingDirectory = $root
  $s.IconLocation = (Join-Path $root "face\chronos.ico") + ",0"
  $s.Description = "Chronos: your personal AI"
  $s.WindowStyle = 7
  $s.Save()
  Write-Output "Shortcut: $link"
}
Write-Output "Starts:   $pythonw -m chronos desktop  (in $root)"
