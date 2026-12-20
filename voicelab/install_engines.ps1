# Installs the candidate voice engines, each in its own environment under
# %USERPROFILE%\.chronos\voicelab, so an experiment can never break Chronos's
# own environment (Chatterbox, for example, pins an older PyTorch).
#   powershell -ExecutionPolicy Bypass -File voicelab\install_engines.ps1 [engine ...]
param([string[]]$Engines = @("piper", "pocket", "chatterbox"))
$ErrorActionPreference = "Continue"
$base = Join-Path $env:USERPROFILE ".chronos\voicelab"
$py311 = (& py -3.11 -c "import sys; print(sys.executable)" 2>$null)
if (-not $py311) { throw "Python 3.11 is needed (winget install Python.Python.3.11)" }
New-Item -ItemType Directory -Force $base | Out-Null

function New-Env($name) {
  $dir = Join-Path $base $name
  if (-not (Test-Path "$dir\Scripts\python.exe")) { & $py311 -m venv $dir }
  & "$dir\Scripts\python.exe" -m pip install --upgrade pip -q
  return "$dir\Scripts\python.exe"
}

foreach ($e in $Engines) {
  Write-Output "=== $e"
  switch ($e) {
    "piper" {
      $p = New-Env "piper"; & $p -m pip install -q piper-tts soundfile numpy
    }
    "pocket" {
      $p = New-Env "pocket"; & $p -m pip install -q torch --index-url https://download.pytorch.org/whl/cpu
      & $p -m pip install -q pocket-tts soundfile numpy "tokenizers<1.0"   # 1.0 dropped get_vocab_size
    }
    "chatterbox" {
      $p = New-Env "chatterbox"
      & $p -m pip install -q "torch==2.6.0" "torchaudio==2.6.0" --index-url https://download.pytorch.org/whl/cu124
      & $p -m pip install -q chatterbox-tts soundfile
    }
  }
  & $p -c "import sys; print('ok', sys.version.split()[0])"
}
Write-Output "=== done"
