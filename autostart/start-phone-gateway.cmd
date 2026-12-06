@echo off
rem Run at logon by the "Assistant phone gateway" task: wait for the model server and Hermes, then start the gateway.
title Assistant phone gateway - closing this window disconnects the phone
echo Waiting for Assistant services in Ubuntu (usually 1-3 minutes after logon)...
:wait
curl.exe -s -f -o nul --max-time 5 http://127.0.0.1:8000/health && curl.exe -s -f -o nul --max-time 5 http://127.0.0.1:8642/health && goto ready
timeout /t 5 /nobreak >nul
goto wait
:ready
echo Starting the gateway on 127.0.0.1:8765...
call "%~dp0..\sidecars\phone-gateway\start.cmd"
echo.
echo Assistant phone gateway stopped.
pause
