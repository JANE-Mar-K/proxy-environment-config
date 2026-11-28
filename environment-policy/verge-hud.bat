@echo off
setlocal
for /f "tokens=1,2,*" %%A in ('findstr /b /c:"home = " "%~dp0.venv\pyvenv.cfg"') do set "pythonHome=%%C"
if not defined pythonHome exit /b 1
if not exist "%pythonHome%\pythonw.exe" exit /b 1
start "" "%pythonHome%\pythonw.exe" -B "%~dp0na-hud.pyw"
