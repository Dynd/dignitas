@echo off
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -c "import numpy, scipy, cv2, pypdf" >nul 2>nul
if errorlevel 1 (
  echo Installing the Python packages Crown Matcher needs. This only happens once.
  %PY% -m pip install -r requirements.txt
)
%PY% crown_matcher_app.py
if errorlevel 1 pause
