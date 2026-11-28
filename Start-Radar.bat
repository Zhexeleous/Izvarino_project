@echo off
setlocal
cd /d "%~dp0"
py -3 -c "import sqlite3, sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1
if not errorlevel 1 (
    py -3 radar.py ui
    exit /b
)
python -c "import sqlite3, sys; sys.exit(sys.version_info < (3, 8))" >nul 2>&1
if not errorlevel 1 (
    python radar.py ui
    exit /b
)
start "" "radar-review.html"
