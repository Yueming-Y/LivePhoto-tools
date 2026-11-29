@echo off
cd /d "%~dp0"
py -B -c "import sys; sys.path.insert(0, 'web/.deps'); import numpy" >nul 2>&1
if errorlevel 1 if exist "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" goto bundled
py -B web\server.py --open
goto done

:bundled
"%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -B web\server.py --open

:done
if errorlevel 1 pause
