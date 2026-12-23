@echo off
rem Chronos setup: a Python 3.11 environment at %USERPROFILE%\.chronos\venv
rem (outside this folder, so the folder can be moved), the packages, the
rem tool registration for typed sessions, and the local voice models.
rem   setup.bat        install; uses the graphics card if it's an NVIDIA one
rem   setup.bat cpu    install for the CPU only (smaller download)
rem The GPU build of PyTorch (about 2.5 GB) runs both the voice and speech
rem recognition on the card: its CUDA libraries serve Whisper too.
setlocal
cd /d "%~dp0"
set "VENV=%USERPROFILE%\.chronos\venv"
set "PY=%VENV%\Scripts\python.exe"

if not exist "%PY%" (
  echo Creating the Python environment...
  py -3.11 -m venv "%VENV%" 2>nul || py -3.12 -m venv "%VENV%" 2>nul
  if not exist "%PY%" (
    echo.
    echo Chronos needs Python 3.11 or 3.12 ^(the voice engine doesn't support 3.13+ yet^).
    echo Install it with:  winget install Python.Python.3.11
    pause
    exit /b 1
  )
)
echo Installing packages. The first run downloads about 1 GB; it is not stuck.
"%PY%" -m pip install --upgrade pip -q
"%PY%" -m pip install -r requirements.txt || goto :fail
set "GPU="
where nvidia-smi >nul 2>nul && set "GPU=1"
if /i "%~1"=="cpu" set "GPU="
if defined GPU (
  echo NVIDIA card found: installing the GPU build of PyTorch ^(about 2.5 GB^)...
  "%PY%" -c "import torch,sys; sys.exit(0 if torch.version.cuda else 1)" 2>nul || (
    "%PY%" -m pip install --force-reinstall --no-deps "torch<2.16" --index-url https://download.pytorch.org/whl/cu126 || goto :fail
  )
)
rem Your own files start from the public templates; existing ones are never touched.
if not exist "chronos.json" copy /y "chronos.example.json" "chronos.json" >nul
if not exist "CLAUDE.md" copy /y "templates\CLAUDE.md" "CLAUDE.md" >nul
if not exist "AGENTS.md" copy /y "templates\AGENTS.md" "AGENTS.md" >nul
if not exist "vault\" xcopy /e /i /q "templates\vault" "vault" >nul
echo Registering Chronos's tools for typed sessions...
"%PY%" scripts\register_mcp.py || goto :fail
echo Putting a Chronos shortcut on your Desktop...
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install_shortcut.ps1
echo Downloading the voice and hearing models and checking everything...
"%PY%" -m chronos doctor
echo.
echo Done. Start Chronos from the Desktop shortcut or chronos.bat.
echo New here? Put your name and city in CLAUDE.md and chronos.json, or run
echo chronos.bat chat and ask Chronos to personalize itself.
pause
exit /b 0
:fail
echo.
echo Setup failed; the reason is above. Ask Chronos (chronos.bat chat) to fix it.
pause
exit /b 1
