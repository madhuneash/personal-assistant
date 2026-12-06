@echo off
rem Enrol, list or delete voices:  voice-id.cmd enrol NAME --admin   |  list  |  delete NAME
"%~dp0.venv\Scripts\python.exe" "%~dp0voiceid.py" %*
