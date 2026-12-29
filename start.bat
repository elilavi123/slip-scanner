@echo off
rem Double-click on Windows. Sets up a private Python environment the first time, then opens the app.
title Slip Scanner
cd /d "%~dp0"
if not exist requirements.txt goto notunzipped

set "PY=py -3"
%PY% -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 goto havepython
set "PY=python"
%PY% -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 goto havepython
echo Python is not installed, or it is older than version 3.9.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
echo Then double-click start.bat again.
pause
exit /b 1

:havepython
if not exist ".venv\ready" goto setup
fc /b requirements.txt ".venv\ready" >nul 2>&1
if errorlevel 1 goto setup
goto run

:setup
echo Setting up. This takes a minute or two and only happens the first time...
%PY% -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
copy /y requirements.txt ".venv\ready" >nul

:run
echo Keep this window open while you use the app. Close it to stop.
".venv\Scripts\python.exe" server.py
echo.
echo The app has stopped.
pause
exit /b 0

:notunzipped
echo Please unzip the folder first: right-click the zip, choose Extract All, then open start.bat from the new folder.
pause
exit /b 1

:failed
echo Setup failed. Copy the message above and send it to whoever shared this with you.
pause
exit /b 1
