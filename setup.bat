@echo off
setlocal
cd /d "%~dp0"

rem â”€â”€ Pick a working Python on this machine â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
set "PY="
where python >nul 2>nul && python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  echo [setup] Python 3 was not found in PATH.
  echo [setup] Install Python 3.10+ from https://python.org
  echo [setup] and tick "Add python.exe to PATH" during setup.
  pause
  exit /b 1
)

echo [setup] Using %PY%
echo [setup] Upgrading pip ...
%PY% -m pip install --upgrade pip

echo.
echo [setup] Installing Python dependencies ...
%PY% -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo [setup] Python dependency install failed. Fix the error above and rerun.
  pause
  exit /b 1
)

echo.
where node >nul 2>nul
if errorlevel 1 (
  echo [setup] Node.js not found - skipping the WhatsApp sidecar.
  echo [setup] Install Node.js 18+ to enable WhatsApp, then run setup.bat again.
  goto done
)
where npm >nul 2>nul
if errorlevel 1 (
  echo [setup] npm not found - skipping the WhatsApp sidecar.
  goto done
)

echo [setup] Installing WhatsApp sidecar dependencies ...
pushd "mcp_servers\whatsapp\sidecar"
call npm install
popd

:done
echo.
echo [setup] Done. Start STONICA with run.bat
pause
endlocal
