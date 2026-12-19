# Validation (supplied 35-page scanned SBI statement)

- Rows found: 371 (count checked independently against page images).
- Result: 342 Successful, 24 Partial, 5 Requires manual review. No date/amount two-pass OCR disagreements.
- Balance column was blacked out in the supplied file, so Balance is blank.
- Manually verified: 147 rows (~40%) across 14 pages, 9 fields each = 1,323 field comparisons.
  Exactly 1 wrong value (a bank code read `U0B` instead of `UOB`), and that row is flagged "Requires manual review".
  0 silent errors among the verified rows.
- Known flagged-and-wrong rows in the full run: 4 (names `PRAMOD WM`, `PARTHA S$`, bank code `U0B`; one more unresolved vote).
- Caveats: verification was a visual comparison on downsized page images by the tool author; the other ~224 rows
  rely on automated checks and have not been individually eyeballed. No overall accuracy percentage is claimed.
- Tests: the automated suite passes; image-only OCR tests require Tesseract, and the real-statement test requires local statement data.
