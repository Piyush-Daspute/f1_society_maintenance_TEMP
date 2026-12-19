#!/usr/bin/env bash
cd "$(dirname "$0")"
command -v tesseract >/dev/null || echo "NOTE: install Tesseract OCR (apt install tesseract-ocr / brew install tesseract) to read scanned PDFs."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --disable-pip-version-check -r requirements.txt
.venv/bin/python -m statement_extractor "${@:-serve}"
