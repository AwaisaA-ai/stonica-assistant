@echo off
setlocal
cd /d "%~dp0"

rem â”€â”€ Pick a working Python on this machine â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
rem No .venv and no hardcoded path: any Windows user / PC works.
rem "python" is preferred so setup.bat and run.bat always agree on the same
rem interpreter; the -c probe rejects the Microsoft Store stub.
set "PY="
where python >nul 2>nul && python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  echo [run] Python 3 was not found in PATH.
  echo [run] Install Python 3.10+ from https://python.org
  echo [run] and tick "Add python.exe to PATH" during setup.
  pause
  exit /b 1
)

echo [run] Starting STONICA with %PY% ...
%PY% main.py %*
if errorlevel 1 pause
endlocal
