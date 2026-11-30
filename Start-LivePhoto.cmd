@echo off
setlocal
cd /d "%~dp0"
set "LIVEPHOTO_BUNDLED_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"

py -B web\server.py --check-dependencies >nul 2>&1
if not errorlevel 1 goto default
py -3.11 -B web\server.py --check-dependencies >nul 2>&1
if not errorlevel 1 goto python311
py -3.12 -B web\server.py --check-dependencies >nul 2>&1
if not errorlevel 1 goto python312
if exist "%LIVEPHOTO_BUNDLED_PY%" goto bundled

:default
py -B web\server.py --open
goto done

:python311
py -3.11 -B web\server.py --open
goto done

:python312
py -3.12 -B web\server.py --open
goto done

:bundled
"%LIVEPHOTO_BUNDLED_PY%" -B web\server.py --open

:done
if errorlevel 1 pause
