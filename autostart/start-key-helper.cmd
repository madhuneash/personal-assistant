@echo off
rem Run at logon by the "Assistant key helper" task. Answers the encryption service when it needs the master key.
title Assistant key helper - closing this stops all encryption and decryption
echo Key helper running. Keep this window minimised.
"%~dp0..\sidecars\laptop-voice\.venv\Scripts\python.exe" "%~dp0..\services\data-service\key_helper.py" run
pause
