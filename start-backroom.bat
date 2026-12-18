@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>&1 && (set "PY=py -3") || (set "PY=python")
%PY% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
    echo Backroom needs Python 3.11 or newer.
    echo Install it from https://www.python.org/downloads/
    echo On the first screen, check "Add python.exe to PATH".
    pause
    exit /b 1
)

if not exist ".venv\Scripts\backroom.exe" (
    %PY% -m venv .venv
    if errorlevel 1 goto fail
    .venv\Scripts\python.exe -m pip install -e .
    if errorlevel 1 goto fail
)

if not "%~1"=="" (
    .venv\Scripts\backroom.exe open --dir "%~1" --import
    goto done
)

.venv\Scripts\backroom.exe demo
if errorlevel 1 goto fail
.venv\Scripts\backroom.exe open --dir demo-shop --import
goto done

:fail
echo Backroom did not start.
pause
exit /b 1

:done
endlocal
