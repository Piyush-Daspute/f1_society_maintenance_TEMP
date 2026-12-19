# Description formats found in the supplied statement

All 371 rows fall into the layouts below. Line breaks in the statement are *cell wraps*, not field ends;
the parser first re-joins the wrapped text (a wrap after `/`, `-`, `*` or before `/`, `*` carries no space,
any other wrap was a space; the NEFT reference is hard-wrapped mid-number so it is joined with no space).

| Layout | Statement category | Example (sanitized) | Fields taken |
|---|---|---|---|
| IMPS | `DEP TFR` | `IMPS/509100000001/ICI-XX422-` `RAVI K/F1501Apri` | RRN (12 digits) = **Transaction ID**; `ICI` = bank code; `XX422` = masked remitter a/c; name; remark (flat/purpose/month) |
| NEFT | `DEP TFR` | `NEFT*ICIC0SF0002*ICIN10900000` `1670*NEHA JOSHI` | IFSC; **UTR = the two wrapped halves joined** (`ICIN109000001670`); name; optional `*XX` tail kept out of the name |
| UPI | `DEP TFR` | `UPI/CR/102500000001/DAS` `ANIK/HDFC/chefjhingu/702` | direction (CR/DR); UPI RRN (12 digits) = **Transaction ID**; name; 4-letter bank code; UPI id (**Sender UID**); remark |
| INB (internet banking) | `DEP TFR` | `INB MBS` `RKGAIKWAD604MaintNOCapril` `0010995170996 OF Mr. ROHIDAS` `KISAN GAIK` | remitter's SBI **account number** (not a transaction id); name after `OF`; remark tag (`RKGAIKWAD`, **Sender UID**), flat, purpose, month. Some rows have no `MBS` (`INB SUKUR Main Apr Jun 25`) |
| Cheque presented (our cheque paid) | `CAS PRES CHQ` | `Chq No. 319510 UBI   MANGALAM` `SECURITY SERVICE`  or  `Chq 319557 Sess 6 MANGAL` `SECURITY FORCE 000048298` | cheque no. (also in the Cheque column), bank code, **payee**; newer layout adds clearing session + clearing serial |
| Cheque debited | `DR THRU CHQ` | `SBI   000022MSEDCL` | bank, instrument serial, payee (blank for `sbi` / `trf` / `trf to tdr` remarks) |
| Cheque transfer withdrawal | `CAS CHQ XFER WD` | `CHEQUE TRANSFER TO` `0033281914633 OF Ms. SONALI` `SAKHARAM GA` | payee a/c number, payee name |
| Cheque deposit (clearing) | `BY CLEARING / CHEQUE` | `ICI   400229021-141342` `400002335` | bank, drawee MICR, cheque no.; **depositor not stated** |
| Cheque deposit (branch) | `CREDIT` | `Chq 426941 AXS PrBr 16902` | cheque no., bank; **depositor not stated** |
| Cash withdrawal | `CAS CASH CHEQUE` | `CASH WITHDRAWAL BY CHQ` | cheque no. from column |
| Sweep | `SWEEP TFR DR` / `SWEEP TRF CREDT` | `0044656714365` / `SWEEP DEPOSIT BY TRANSFER` `0044656714365 OF SRINIDHI` `COOPERATIVE` | linked account; the Cheque column on sweep credits refers to the related cheque |
| Bank charge | `AC KEEPING FEES` | `AC KEEPING FEES` | — |

## The long numbers on each row (what is and is not a transaction ID)

| Number | Looks like | Verdict (checked across all rows) |
|---|---|---|
| `0099509044300` (last line of every NEFT) | a reference | **Constant on all NEFT rows** → generic bank narration code, never a UTR |
| `0098…162…` (IMPS), `0097…162…` (UPI) | a reference | Shared by many rows with different transactions → generic narration code |
| `0010995170996` after `OF` (INB) | a reference | Same value on every row of the same payer → the payer's **account number** |
| NEFT `UBIN…*0019839392` + `74` | split number | The two halves joined (`001983939274`) is a unique 12-digit UTR |
| NEFT `ICIN…`, `IN12…`, `HDFCH…`, `AXOIR…`, `KKBKH…` | prefix + digits | 16-character UTRs, unique per row; length is used as an OCR check |
| IMPS / UPI 12-digit number | RRN | Unique per row → Transaction ID |

The tool reports a repeated value under *Candidate References* with a note like “repeats on N rows; NOT a transaction ID”,
and checks that no genuine Transaction ID appears on two rows.

## Flat numbers
`F1501Apri` is read as wing **F1** + flat **501** + `Apri` (the same payer also writes `501 june` and `F1 501 Ju`), so the
flat is reported as `501` (confidence *explicit*). Bare 3-digit numbers (`702`, `403july`, `RKGAIKWAD604…`) are reported with
confidence *possible*. Truncated references (`F140`, `F1 4`) are **not** guessed. Numbers that are not flats
(`Jun 25`, `Shop No 3`, `SHOP-2`, `2025`) are ignored.
