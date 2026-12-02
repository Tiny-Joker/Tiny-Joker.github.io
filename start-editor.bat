@echo off
cd /d "%~dp0"
start "" /B "C:\Users\72485\.workbuddy\binaries\python\versions\3.13.12\python.exe" editor_server.py
ping -n 2 127.0.0.1 >nul
start "" http://127.0.0.1:8788/
echo Notes editor started at http://127.0.0.1:8788/
echo Close the python process to stop the server.
