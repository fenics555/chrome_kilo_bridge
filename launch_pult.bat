@echo off
rem chrome_kilo_bridge: launch HTTP pult with Python cache OUTSIDE the root and clean it each start.
set PYTHONPYCACHEPREFIX=%~dp0.cache\pycache
if exist "%~dp0.cache\pycache" rmdir /s /q "%~dp0.cache\pycache"
python -X utf8 "%~dp0bridge_http.py" %*