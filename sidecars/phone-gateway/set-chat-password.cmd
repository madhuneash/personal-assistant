@echo off
rem Choose the password that unlocks typed chat with Assistant on the phone (once per app session).
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -I "%~dp0textlock.py" set
pause
