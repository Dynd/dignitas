@echo off
setlocal
cd /d "%~dp0"
title Building Crown Matcher
echo.
echo  Building Crown Matcher.exe. This takes a few minutes and needs internet the first time.
echo.
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% --version >nul 2>nul || (echo  Python was not found. Install it from python.org, then run this again. & goto :fail)

rem Tesseract OCR reads Oqcam's picture-only report PDFs. It is copied into the program.
if not defined TESSERACT_DIR set "TESSERACT_DIR=C:\Program Files\Tesseract-OCR"
if not exist "%TESSERACT_DIR%\tesseract.exe" (
  echo  Installing Tesseract OCR with winget...
  winget install -e --id UB-Mannheim.TesseractOCR --silent --accept-package-agreements --accept-source-agreements
)
if not exist "%TESSERACT_DIR%\tesseract.exe" (
  echo  Tesseract OCR could not be installed automatically.
  echo  Install it from https://github.com/UB-Mannheim/tesseract/wiki with the default options, then run this again.
  goto :fail
)

if not exist build_env (
  echo  Creating a private build environment...
  %PY% -m venv build_env || goto :fail
)
call build_env\Scripts\activate.bat || goto :fail
echo  Installing PyInstaller and the packages Crown Matcher uses...
python -m pip install --upgrade pip --quiet || goto :fail
python -m pip install -r requirements-build.txt --quiet || goto :fail
echo  Packaging...
pyinstaller --noconfirm --clean crown_matcher.spec || goto :fail
echo.
echo  Done. The program is in:  %cd%\dist\Crown Matcher
echo  Copy that whole folder to the sorting PC and double-click "Crown Matcher.exe".
echo.
explorer "dist"
pause
exit /b 0
:fail
echo.
echo  The build stopped. The messages above say why.
pause
exit /b 1
