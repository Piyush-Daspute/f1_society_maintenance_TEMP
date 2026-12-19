@echo off
rem Drag a statement PDF/XLSX onto this file to produce Excel + CSV next to it (no browser needed).
setlocal
cd /d "%~dp0"
if "%~1"=="" (echo Drag a statement PDF or Excel file onto this file. & pause & exit /b 1)
if not exist .venv\Scripts\python.exe (echo Run run_windows.bat once first to set things up. & pause & exit /b 1)
if exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" set "TESSERACT_CMD=%ProgramFiles%\Tesseract-OCR\tesseract.exe"
.venv\Scripts\python.exe -m statement_extractor extract "%~1" -o "%~dp1extracted_output"
echo.
echo Done. Files are in "%~dp1extracted_output"
pause
