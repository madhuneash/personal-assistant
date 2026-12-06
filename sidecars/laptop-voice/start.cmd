@echo off
rem Start the Assistant laptop voice sidecar (double-click or run from any terminal).
rem Needs vLLM and the Hermes gateway (API on 127.0.0.1:8642) running in Ubuntu.
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -I "%~dp0voice_assistant.py"
