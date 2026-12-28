@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B "%~dp0builder.py" %*
set "ret=%errorlevel%"
if not "%ret%"=="0" if "%~1"=="" pause
exit /b %ret%
