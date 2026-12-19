# Bank Statement Extractor

Turns a bank-statement PDF (scanned/image-only or text) or Excel file into structured transactions:
Excel workbook + CSV. It is a **file-processing tool only**: no banking API, no Gmail, no credentials,
nothing is approved or recorded automatically, and the review UI listens on 127.0.0.1 only.

## Install and run

**Windows:** install Python 3.10+, then double-click `run_windows.bat`. It creates a `.venv`, installs
dependencies, offers to install Tesseract OCR (via winget) and opens the review UI at http://127.0.0.1:8765.
For drag-and-drop extraction use `extract_windows.bat`. `build_exe.bat` builds a `.exe` with PyInstaller
(must be run on Windows; no .exe is shipped because none could be built on Linux).

**Linux/macOS:** `./run_linux_mac.sh` (needs `tesseract` installed).

**CLI:** `python -m statement_extractor extract statement.pdf -o output` ; `python -m statement_extractor serve`

Tesseract is needed for scanned pages. Set `TESSERACT_CMD` if it is not on PATH.

## Output
Sheets: Extracted Transactions, Review Required (reason + suggestion), Summary, Debug (OCR). CSV is UTF-8 with BOM.
Columns include Post/Value Date, Original Description (never modified), Normalized Description, Payment Type,
Sender/Payee Name, Sender UID, Bank/IFSC, Transaction ID, Account Identifier, Cheque Number, Amount, Direction,
Balance, Flat, Other Details, Extraction Status, Confidence.
Spreadsheet exports keep statement text as text; CSV prefixes formula-like values with an apostrophe.

Status: **Successful** (all checks passed), **Partial** (minor uncertainty, e.g. an OCR repair or a vote),
**Requires manual review** (conflict or unreliable field). Uncertain fields are left blank or flagged, never invented.

## Rules worth knowing
- Salutations (Mr./Ms.) are stripped from names; the original description keeps them.
- Long codes shared by many rows (e.g. `0099509044300`, `0098…162…`, `0097…162…`) are generic narration codes, not transaction IDs.
- INB `0010995170996 OF <name>` is the payer's account number -> "Account Identifier", not Transaction ID.
- NEFT UTR = the two wrapped halves joined (16-char alphanumeric, or 12 digits for UBIN).
- `F1501Apri` is read as wing F1, flat 501 (confidence explicit); bare numbers are only "possible".
- Bank name is inferred only for well-known codes; otherwise the raw code is kept.
- OCR repairs (O->0 in IFSC, `UP|`->`UPI`, ...) are recorded in notes.

## Tests
`pip install -r requirements-dev.txt && pytest -q tests`. `tests/test_real_statement.py` runs only
when `STATEMENT_PDF` and `VERIFIED_ROWS` are set, so no real data is in the repo.

## Privacy
`private/`, `*.pdf` and `output/` are git-ignored. `sample_output/` contains a **sanitized** sample (names, IDs, account numbers replaced).
See `docs/FORMATS.md` and `docs/VALIDATION.md`.
