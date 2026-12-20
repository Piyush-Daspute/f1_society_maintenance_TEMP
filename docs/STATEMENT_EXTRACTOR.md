# Statement extractor tab: how it works

The **Statement extractor** tab turns a bank statement (scanned PDF, text PDF or Excel) into one structured row per
transaction, lets you assign each credit to a flat, and sends a receipt for it. It is a file-processing tool: it never
connects to a bank, Gmail or any banking API, and it never records or emails anything on its own.

## 1. Using the tab

1. **Upload** a `.pdf`, `.xlsx` or `.xlsm` statement and press *Extract transactions*. A progress bar follows the pages.
2. **Review.** The table shows date, type, name, transaction ID, amount, status and flat. Filters: *All*, *Needs review*,
   *Partial*, *Extracted*. Search covers every field.
3. **Open a row** to see the original description (never changed), the scanned row image, why it was flagged, other details
   (flat, purpose, months) and the parsed fields. Any parsed field can be corrected (the original value is kept in
   "Corrected: field (was ...)"). Tick *I have checked this row* when you have verified it.
4. **Choose the flat** for each credit in the *Flat* column. *Fill suggested flats* fills only empty choices (see 4); nothing is sent.
5. **Send the receipt** from the row's detail pane. Pick *Maintenance* or *Other* (with a reason). The app asks you to confirm,
   records the payment and emails the receipt PDF to the flat's saved email.
6. **Download** Excel or CSV at any time.

### Status meaning
| Shown | Meaning |
|---|---|
| Extracted (data value `Successful`) | every check passed |
| Partial | usable, but something was repaired or voted (e.g. an OCR slip fixed); worth a glance |
| Review (`Requires manual review`) | a field conflicts or is unreliable; fields that could not be read are left blank |
| Emailed / Email failed / No email / Sending | receipt state once a receipt exists for the row |

## 2. Receipt rules (what the buttons do)

* Only **credits** get receipts, and only rows that are *Extracted* or that you ticked as checked.
* A flat must be chosen and must have a saved email. Otherwise nothing is recorded.
* **Maintenance** receipt: recorded like a normal maintenance payment (payment date = the statement's value date, no
  interest added), method from the payment type (UPI, cheque, or bank transfer for NEFT/IMPS/INB). Dates before the ledger
  start (`app/ledger.py: START`) cannot be maintenance receipts.
* **Other** receipt: recorded as an "Other" payment with your reason, shown in the receipt PDF and email. It does not touch
  the monthly maintenance ledger. A reason typed for a Maintenance receipt is ignored.
* The saved payment reference is the real transaction ID, or the cheque number for cheques. Never a guessed value.
* **One receipt per statement row.** A fingerprint (sha256 of value date, amount, direction, transaction ID, cheque number
  and original description, plus an occurrence number for truly identical rows) is stored in `extractor_receipts`. Uploading
  the same statement again cannot create a second receipt. A payment that already has the same reference also blocks it.
* If the email fails (no sender configured, bad address) the payment is still recorded; use *Retry email*.

## 3. How extraction works

```
PDF/Excel -> pdf_reader -> row_extractor (+ ocr, ocr_vote) -> RawRow
RawRow -> transaction_builder -> description_parser (normalize, payment_type, sender/cheque parsers, remark)
       -> validation -> scoring -> consistency -> Transaction -> export / API
```

| Stage | Module | What it does |
|---|---|---|
| Read | `pdf_reader.py` | A page with 80+ characters of text is read from its text layer (pdfplumber tables). Image-only pages go to OCR. Mixed PDFs are handled page by page. |
| Rows | `row_extractor.py` | For scanned pages: finds the blue header/footer bands and the printed horizontal rules, cuts the page into row strips, and cuts each strip into the fixed statement columns (Post Date, Value Date, Description, Cheque No, Debit, Credit, Balance). Each cell is OCR'd separately, so columns can never mix. Empty cells are skipped; a blacked-out Balance column is detected and left blank. A first row on a new page with no dates or amounts is a wrapped continuation and is appended to the previous row (`merge_page_break`). |
| OCR | `ocr.py`, `ocr_vote.py` | Tesseract on each cell, upscaled. The description is read twice; the two readings are compared by the **fields they produce**, not their raw text. On disagreement or a messy parse, six more passes (other scales, binarised, other page modes) vote. Outcome is recorded: `agree`, `majority n/m`, `shape-valid`, or `unresolved`. Dates, amounts and the cheque cell get a second read to catch disagreement. |
| Normalise | `normalize.py` | Splits category (`DEP TFR`, `CAS PRES CHQ`...), body, the trailing narration code and the `AT 16902 ANAND NAGAR` footer, and re-joins wrapped lines (no space after `/ - *` or before `/ *`; the NEFT UTR is joined with no space). `original_description` is stored untouched next to `normalized_description`. |
| Type | `payment_type.py` | Picks NEFT, IMPS, UPI, INB, Cheque, Sweep, Cash, Bank charge from the category and body. |
| Parse | `sender_parsers.py`, `cheque.py`, `remark.py`, `bank_codes.py` | One rule-based parser per layout (no giant regex): name, UPI id / remitter tag, bank code or IFSC, transaction ID, account identifier, cheque number, flat, purpose, months. Known OCR slips are repaired by structure (`UP\|` to `UPI`, `IMP$` to `IMPS`, `O`/`0` in an IFSC, `Chg` to `Chq`, stray spaces in numbers) and each repair is written to the row's notes. |
| Validate | `validation.py`, `transaction_builder.py` | Dates must parse; amounts must match Indian digit grouping; exactly one of debit/credit; the cheque column is reconciled with the description; the sign must agree with the payment direction (e.g. `UPI/CR` must be a credit). |
| Score | `scoring.py` | Each problem has a severity (review, partial, info). Status comes from the worst one. Confidence = mean OCR confidence minus penalties (review 0.30, partial 0.08, info 0.03). |
| Cross-check | `consistency.py` | Looks across rows: chronological order, a transaction ID seen twice (all rows flagged, never merged), a bank code seen once that is one letter away from a common one, a name seen once that is 1-2 letters from a frequent name on the same account/UPI id. |

Layouts and which long numbers are real references are documented in
[`bank_statement_extractor/docs/FORMATS.md`](../bank_statement_extractor/docs/FORMATS.md). Short version: only the
real UTR/RRN becomes **Transaction ID**. The constant narration codes (the 13-digit code ending every NEFT row, the `0098...162...`/`0097...162...`
codes) and the INB payer account number are shown as candidates or Account Identifier and are never treated as transaction IDs.

### Rules the tool follows
* Never changes the original description; never invents a transaction ID or any other field.
* A field it cannot read reliably is left blank and the row is flagged.
* Never merges two transactions because they look alike. Direction (debit/credit) is preserved.
* Salutations (Mr./Ms.) are removed from the *parsed* name only.
* Bank name is inferred only for well-known codes; otherwise the raw code is shown.

## 4. Flat suggestions
A suggestion comes from (1) a flat you assigned earlier to the same sender (table `extractor_flat_memory`, keyed by payment
type plus UPI id or name), else (2) a flat number found in the description (`F1501Apri` = flat 501), if a flat with that
number exists. It is only a suggestion; you must still pick or accept it. *Fill suggested flats* never sends anything.

## 5. API (all under `/api/extractor`, sign-in required)
| Method and path | Purpose |
|---|---|
| `GET /status` | is the extractor available, ledger start month |
| `POST /extract` | upload a statement, returns `job_id` |
| `GET /jobs/{id}` | progress and status |
| `GET /jobs/{id}/transactions` | extracted rows |
| `PATCH /jobs/{id}/transactions/{row}` | correct fields or tick reviewed (original description cannot be edited) |
| `GET /jobs/{id}/rows/{row}/image` | the scanned row image |
| `GET /jobs/{id}/export.xlsx` and `.csv` | downloads |
| `GET /jobs/{id}/links` | per-row flat, suggestion, receipt state |
| `PUT /jobs/{id}/transactions/{row}/flat` | assign or clear a flat |
| `POST /jobs/{id}/assign-suggested` | fill empty flats from suggestions |
| `POST /jobs/{id}/transactions/{row}/receipt` | record the payment and email the receipt (`category`, `comment`) |

## 6. What is stored
* The uploaded statement is deleted from disk as soon as extraction finishes; exports and row images live in a temporary
  folder removed on shutdown. Jobs are kept **in memory**, so a restart loses the table (re-upload; receipts already sent are safe).
* In the database only: the receipts you create (normal `payments` rows) plus `extractor_receipts` (fingerprint, payment id,
  flat) and `extractor_flat_memory` (sender key, flat). No statement text or bank details are stored.
* Bank statements are personal data. Do not commit statements or exports; `.gitignore` already excludes `*.pdf`, `output/`, `private/`.

## 7. Requirements and limits
* Scanned PDFs need the **Tesseract** program (`tesseract` on PATH, or set `TESSERACT_CMD`). Text PDFs and Excel do not.
* One server process only (jobs are in memory). A 35-page scanned statement took roughly 3 to 4 minutes on 2 CPUs.
* Built and tuned on one SBI statement layout. Other banks/layouts will extract as *Partial/Review* until a parser is added
  for them. Excel input needs columns named like Post Date, Value Date, Description, Cheque/Reference, Debit, Credit.
* Measured accuracy: see [`VALIDATION.md`](../bank_statement_extractor/docs/VALIDATION.md). The unverified rows have not been
  individually checked, so always review *Partial* and *Review* rows.

## 8. Command line and tests
`python -m statement_extractor extract statement.pdf -o output [--sanitize]` (run from `bank_statement_extractor/`) writes
the Excel and CSV without the web app; `--sanitize` replaces names and numbers so a sample can be shared.
Tests: `pytest -q tests` in the repo root (app + receipt flow) and in `bank_statement_extractor/` (parsers, OCR, API).
A regression test against a real statement runs only when `STATEMENT_PDF` and `VERIFIED_ROWS` are set.
