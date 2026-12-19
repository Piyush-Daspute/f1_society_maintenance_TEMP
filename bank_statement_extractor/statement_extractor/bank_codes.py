"""Bank code helpers. Names are only given for codes whose meaning is unambiguous and are always
labelled 'inferred'; unknown codes are kept as printed with no name."""
import re

IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")

# 4-letter IFSC prefixes (the first four characters of an IFSC are the bank's code)
IFSC_PREFIX_NAMES = {
    "SBIN": "State Bank of India", "HDFC": "HDFC Bank", "ICIC": "ICICI Bank",
    "UTIB": "Axis Bank", "KKBK": "Kotak Mahindra Bank", "UBIN": "Union Bank of India",
    "YESB": "Yes Bank", "PUNB": "Punjab National Bank", "TBSB": "Thane Bharat Sahakari Bank",
    "BARB": "Bank of Baroda", "IDFB": "IDFC First Bank", "CNRB": "Canara Bank",
}
# 3-letter codes SBI prints for IMPS / cheque narrations
SHORT_CODE_NAMES = {"ICI": "ICICI Bank", "KMB": "Kotak Mahindra Bank", "HDF": "HDFC Bank",
                    "UBI": "Union Bank of India", "SBI": "State Bank of India",
                    "AXS": "Axis Bank", "BOM": "Bank of Maharashtra", "UCO": "UCO Bank"}


def bank_name_for(code: str) -> str:
    c = (code or "").upper()
    return IFSC_PREFIX_NAMES.get(c[:4]) if len(c) >= 4 and c[:4] in IFSC_PREFIX_NAMES and len(c) != 3 \
        else SHORT_CODE_NAMES.get(c, "")


def repair_ifsc(token: str) -> tuple[str, bool]:
    """The 5th IFSC character is always the digit zero, so 'ICICO...' -> 'ICIC0...' is a
    deterministic OCR repair. Returns (ifsc, was_repaired)."""
    t = re.sub(r"[^A-Za-z0-9]", "", token).upper()
    if len(t) == 11 and t[4] == "O" and t[:4].isalpha():
        return t[:4] + "0" + t[5:], True
    return t, False
