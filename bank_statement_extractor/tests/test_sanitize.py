from statement_extractor.models import RawRow
from statement_extractor.sanitize import sanitize_transaction
from statement_extractor.transaction_builder import build_transaction


def test_wrapped_name_is_removed():
    desc = ("DEP TFR\nINB MBS\nRKSHARMA604MaintNOCapril\n0010000000001 OF Mr. RAJESH\n"
            "KUMAR SHARMA\nAT 16902 ANAND NAGAR, THANE\n(WEST )")
    raw = RawRow(page=1, row_on_page=1, method="excel", post_date="01-04-2025",
                 value_date="01-04-2025", description=desc, credit="5,000.00")
    s = sanitize_transaction(build_transaction(raw, 1))
    blob = (s.original_description + s.sender_name).upper()
    for w in ("RAJESH", "KUMAR", "SHARMA", "RKSHARMA", "0010000000001"):
        assert w not in blob
