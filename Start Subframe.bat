@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv || goto error
)
".venv\Scripts\python.exe" -c "from pathlib import Path; import app, imageio_ffmpeg; raise SystemExit(Path('.venv/subframe-requirements.txt').read_bytes() != Path('requirements.txt').read_bytes())" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto error
    copy /y "requirements.txt" ".venv\subframe-requirements.txt" >nul || goto error
)
".venv\Scripts\python.exe" app.py --open
if errorlevel 1 goto error
exit /b
:error
echo Could not start Subframe. Check Python 3.12 and the messages above.
pause
exit /b 1
