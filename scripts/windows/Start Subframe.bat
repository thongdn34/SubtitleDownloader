@echo off
setlocal
if not exist "%~dp0runtime\python.exe" goto error
"%~dp0runtime\python.exe" -B "%~dp0app\app.py" --open %*
if errorlevel 1 goto error
exit /b 0
:error
echo Could not start Subframe. Extract the complete ZIP to a new folder and check the messages above.
if "%~1"=="" pause
exit /b 1
