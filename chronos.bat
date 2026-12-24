@echo off
rem Chronos launcher. Works from wherever this folder lives.
rem   chronos.bat            start the Chronos desktop app (tray, companion, full window)
rem   chronos.bat browser    the older mode: the face in an Edge app window, no tray
rem   chronos.bat console    the same, plus this console (type here; see live logs)
rem   chronos.bat chat       a typed Claude Code session as Chronos
rem   chronos.bat text       the face and spoken replies, typing instead of the mic
rem   chronos.bat doctor     check every part (doctor --offline skips the live Claude check)
rem   chronos.bat report     save a problem report in Downloads, to read and send to whoever can help
rem   chronos.bat backup     back up memory, reminders, lists, conversations and settings now
rem   chronos.bat restore    put something back from a backup
rem   chronos.bat voices     audition voices
rem   chronos.bat face       the face alone, in demo mode
rem   chronos.bat bench      measure the voice pipeline
rem   chronos.bat voicelab   render every candidate voice and open the audition page
rem   chronos.bat memory search WORDS   search memory (also: stats, reindex, dupes)
setlocal
cd /d "%~dp0"
set "PY=%USERPROFILE%\.chronos\venv\Scripts\python.exe"
set "PYW=%USERPROFILE%\.chronos\venv\Scripts\pythonw.exe"

if /i "%~1"=="chat" (
  where claude >nul 2>nul || set "PATH=%USERPROFILE%\.local\bin;%PATH%"
  claude
  goto :eof
)
if not exist "%PY%" (
  echo Chronos isn't installed yet. Run setup.bat first.
  pause
  exit /b 1
)
if "%~1"=="" goto :windowless
if /i "%~1"=="app" goto :windowless
if /i "%~1"=="browser" ( start "" "%PYW%" -m chronos talk --app & goto :eof )
if /i "%~1"=="console" ( "%PY%" -m chronos talk --app & goto :done )
if /i "%~1"=="text"    ( "%PY%" -m chronos talk --text & goto :done )
if /i "%~1"=="doctor"  ( "%PY%" -m chronos doctor %2 & goto :done )
if /i "%~1"=="report"  ( "%PY%" -m chronos report & goto :done )
if /i "%~1"=="backup"  ( "%PY%" -m chronos backup & goto :done )
if /i "%~1"=="restore" ( "%PY%" -m chronos restore & goto :done )
if /i "%~1"=="voices"  ( "%PY%" -m chronos voices %2 %3 %4 %5 & goto :done )
if /i "%~1"=="face"    ( "%PY%" -m chronos face --demo & goto :done )
if /i "%~1"=="bench"   ( "%PY%" scripts\bench_voice.py %2 %3 & goto :done )
if /i "%~1"=="voicelab" ( "%PY%" voicelab\run.py %2 %3 %4 %5 & goto :done )
if /i "%~1"=="memory"  ( "%PY%" -m chronos memory %2 %3 %4 %5 %6 %7 %8 %9 & goto :done )
if /i "%~1"=="phone"   ( "%PY%" -m chronos phone %2 & goto :done )
"%PY%" -m chronos talk --app %*
goto :done

:windowless
rem pythonw has no console; errors show as a dialog and land in state\chronos.log.
rem Starting it while Chronos already runs just brings its windows back.
start "" "%PYW%" -m chronos desktop
goto :eof

:done
if errorlevel 1 (
  echo.
  echo Something failed. The log is in state\chronos.log
  pause
)
