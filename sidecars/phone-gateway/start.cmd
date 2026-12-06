@echo off
rem Assistant phone gateway on 127.0.0.1:8765. Needs vLLM and the Hermes gateway running in Ubuntu.
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -I "%~dp0gateway.py"
