@echo off
rem OPTIONAL: build a single-file Windows .exe (must be run on Windows). Tesseract OCR must still be installed.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe python -m venv .venv
.venv\Scripts\python.exe -m pip install -q -r requirements.txt pyinstaller
.venv\Scripts\python.exe -m PyInstaller --onefile --name StatementExtractor ^
  --add-data "statement_extractor\static;statement_extractor\static" ^
  --collect-submodules uvicorn --collect-submodules pdfplumber --collect-all pypdfium2 ^
  statement_extractor\__main__.py
echo.
echo Built: dist\StatementExtractor.exe   (run it with no arguments to open the review screen)
pause
