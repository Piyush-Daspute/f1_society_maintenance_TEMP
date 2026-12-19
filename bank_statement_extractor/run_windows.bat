@echo off
setlocal
cd /d "%~dp0"
title Bank Statement Extractor
echo ================================================
echo  Bank Statement Extractor  (runs on this PC only)
echo ================================================

where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.10 or newer is required but was not found.
  echo Install it from https://www.python.org/downloads/  ^(tick "Add python.exe to PATH"^), then run this file again.
  pause & exit /b 1
)

rem --- Tesseract OCR (needed for scanned / image-only PDFs such as SBI statements)
set "TESS="
where tesseract >nul 2>nul && set "TESS=found"
if exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" set "TESS=found" & set "TESSERACT_CMD=%ProgramFiles%\Tesseract-OCR\tesseract.exe"
if exist "%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe" set "TESS=found" & set "TESSERACT_CMD=%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"
if not defined TESS (
  echo.
  echo Tesseract OCR is not installed. It is needed to read scanned PDFs.
  set /p ANSWER="Install it now with winget? (y/n): "
  if /i "%ANSWER%"=="y" (
    winget install --id UB-Mannheim.TesseractOCR -e --accept-source-agreements --accept-package-agreements
    if exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" set "TESSERACT_CMD=%ProgramFiles%\Tesseract-OCR\tesseract.exe"
  ) else (
    echo You can install it later from https://github.com/UB-Mannheim/tesseract/wiki
    echo Text-based PDFs and Excel files will still work without it.
  )
)

if not exist .venv\Scripts\python.exe (
  echo Creating a private Python environment ^(first run only^)...
  python -m venv .venv || (echo Could not create the environment & pause & exit /b 1)
)
echo Checking packages...
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt || (echo Package install failed & pause & exit /b 1)

echo.
echo Opening http://127.0.0.1:8765 in your browser. Close this window to stop.
.venv\Scripts\python.exe -m statement_extractor serve
pause
