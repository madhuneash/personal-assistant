@echo off
rem Run at logon by the "Assistant voice" task: wait for the model server and Hermes, then start the voice sidecar.
title Assistant voice - mic is ON in wake mode (type o + Enter to turn it off)
echo Waiting for Assistant services in Ubuntu (usually 1-3 minutes after logon)...
:wait
curl.exe -s -f -o nul --max-time 5 http://127.0.0.1:8000/health && curl.exe -s -f -o nul --max-time 5 http://127.0.0.1:8642/health && goto ready
timeout /t 5 /nobreak >nul
goto wait
:ready
call "%~dp0..\sidecars\laptop-voice\start.cmd"
echo.
echo Assistant voice stopped. The mic is off.
pause
