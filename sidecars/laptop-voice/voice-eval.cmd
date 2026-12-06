@echo off
rem Score the voice agent:  voice-eval.cmd run  |  record  |  delete
"%~dp0.venv\Scripts\python.exe" "%~dp0voice_eval.py" %*
