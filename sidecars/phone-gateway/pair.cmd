@echo off
rem Print a one-time pairing code for the phone app.
"%~dp0.venv\Scripts\python.exe" "%~dp0devices.py" pair
pause
