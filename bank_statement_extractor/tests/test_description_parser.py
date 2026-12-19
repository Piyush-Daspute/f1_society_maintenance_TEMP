"""Regression tests built from SANITIZED examples of the real statement (names / numbers are fake,
the layouts, wrapping and OCR slips are real)."""
import pytest
from statement_extractor.description_parser import parse_description

FOOT = "\nAT 16902 ANAND NAGAR, THANE\n(WEST )"


def P(text):
    return parse_description(text)[0]


def codes(p):
    return {i.code for i in p.issues}


# ------------------------------------------------------------------ IMPS
def test_imps_basic_wrapped():
    p = P("DEP TFR\nIMPS/509100000001/ICI-XX422-\nRAVI K/F1501Apri\n0098300000095" + FOOT)
    assert (p.payment_type, p.tx_id, p.bank_code, p.account, p.name) == ("IMPS", "509100000001", "ICI", "XX422", "RAVI K")
    assert p.tx_id_type == "IMPS RRN" and p.remark == "F1501Apri" and p.narration_code == "0098300000095"
    assert not [i for i in p.issues if i.severity == "review"]


def test_imps_wrapped_remark_and_lowercase_bank():
    p = P("DEP TFR\nIMPS/509100000002/kmb-XX881-\nMEERA/F1 601 SE\n0098300000095" + FOOT)
    assert (p.bank_code, p.name, p.remark) == ("KMB", "MEERA", "F1 601 SE")


def test_imps_name_with_title_and_trailing_space():
    p = P("DEP TFR\nIMPS/510101381443/RE1-XX425-\nSOHAM /F1 204 Ap\n0098323162097" + FOOT)
    assert p.name == "SOHAM" and p.bank_code == "RE1"


def test_imps_stray_space_in_reference_is_repaired_and_reported():
    p = P("DEP TFR\nIMPS/51860948547 1/ICI-XX941-\nTARA /IMPS Tran\n0098328162092" + FOOT)
    assert p.tx_id == "518609485471" and p.fixes


def test_imps_ocr_dollar_in_keyword():
    p = P("DEP TFR\nIMP$/509100000003/ICI-XX422-\nRAVI K/501 june\n0098308162095" + FOOT)
    assert p.payment_type == "IMPS" and p.tx_id == "509100000003"


def test_imps_short_reference_flagged():
    p = P("DEP TFR\nIMPS/50910000001/ICI-XX422-\nRAVI K/x\n0098308162095" + FOOT)
    assert "imps_ref_length" in codes(p)


# ------------------------------------------------------------------ NEFT
def test_neft_union_bank_numeric_utr_wrapped_mid_number():
    p = P("DEP TFR\nNEFT*UBIN0000001*0019000000\n74*ASHA KUMAR PATIL\n0099509044300" + FOOT)
    assert (p.ifsc, p.bank_code, p.tx_id, p.name) == ("UBIN0000001", "UBIN", "001900000074", "ASHA KUMAR PATIL")
    assert p.tx_id_type == "UTR"
    # the bank's constant narration code must never be reported as the transaction id
    assert p.narration_code == "0099509044300" and p.tx_id != p.narration_code


def test_neft_icici_utr_and_ifsc_zero_repair():
    p = P("DEP TFR\nNEFT*ICICOSF0002*ICIN10900000\n1670*NEHA JOSHI\n0099509044300" + FOOT)
    assert p.ifsc == "ICIC0SF0002" and p.tx_id == "ICIN109000001670"
    assert any("IFSC" in f for f in p.fixes) and not [i for i in p.issues if i.severity == "review"]


@pytest.mark.parametrize("ifsc,l1,l2,utr", [
    ("UTIB0000086", "AXOIR16100", "905908", "AXOIR16100905908"),
    ("HDFC0000001", "HDFCH0039", "7216837", "HDFCH00397216837"),
    ("KKBK0000958", "KKBKH2519", "3893387", "KKBKH25193893387"),
    ("ICIC0SF0002", "IN125313079", "07908", "IN12531307907908")])
def test_neft_other_banks_utr_shapes(ifsc, l1, l2, utr):
    p = P(f"DEP TFR\nNEFT*{ifsc}*{l1}\n{l2}*KIRAN DESAI\n0099509044300" + FOOT)
    assert p.tx_id == utr and not [i for i in p.issues if i.severity == "review"]


def test_neft_name_with_trailing_field_is_not_merged_into_name():
    p = P("DEP TFR\nNEFT*ICIC0SF0002*IN125313079\n07908*MANOJ SHAH*BA\n0099509044300" + FOOT)
    assert p.name == "MANOJ SHAH" and "name_suffix" in codes(p)


def test_neft_quote_instead_of_asterisk():
    p = P('DEP TFR\nNEFT*UBIN0000001"0022620523\n88*ASHA KUMAR PATIL\n0099509044300' + FOOT)
    assert p.tx_id == "002262052388" and p.name == "ASHA KUMAR PATIL" and p.fixes


def test_neft_split_keyword():
    p = P("DEP TFR\nNEF T*ICIC0SF0002*IN125329100\n26938*NEHA JOSHI\n0099509044300" + FOOT)
    assert p.payment_type == "NEFT" and p.tx_id == "IN12532910026938"


def test_neft_bad_utr_length_is_flagged_not_accepted_silently():
    p = P("DEP TFR\nNEFT*HDFC0000001*HDFCH000060\n8454986*KIRAN DESAI\n0099509044300" + FOOT)
    assert "utr_shape" in codes(p)


# ------------------------------------------------------------------ UPI
def test_upi_wrapped_name_and_fields():
    p = P("DEP TFR\nUPI/CR/102500000001/DAS\nANIK/HDFC/chefjhingu/702\n0097736162097" + FOOT)
    assert (p.direction_hint, p.tx_id, p.name, p.bank_code, p.uid, p.remark) == ("Credit", "102500000001", "DAS ANIK", "HDFC", "chefjhingu", "702")
    assert p.tx_id_type == "UPI RRN"


def test_upi_break_before_slash():
    p = P("DEP TFR\nUPI/CR/525060556553/PINAKIN\n/SBIN/shahatiten/UPI\n0097732162091" + FOOT)
    assert p.name == "PINAKIN" and p.bank_code == "SBIN" and p.uid == "shahatiten"


def test_upi_mobile_number_as_upi_id():
    p = P("DEP TFR\nUPI/CR/897934834222/VIJAY\nKU/ICIC/9422680295/Paym\n0097738162095" + FOOT)
    assert p.uid == "9422680295" and p.bank_code == "ICIC"


def test_upi_ocr_pipe_for_I():
    p = P("DEP TFR\nUPI/CR/509839867406/JAYANT\nK/ICIC/jayantpati/UP|\n0097734162099" + FOOT)
    assert p.remark == "UPI" and not [i for i in p.issues if i.severity == "review"]


def test_upi_remark_continues_over_lines_and_mentions_cheque():
    p = P("DEP TFR\nUPI/CR/532791934533/JYOTII\nP/SBIN/jyotiithos/UPI\nChq 141348 ICI 400002335 Sess\n1 39 Image not clea\n0097732162091" + FOOT)
    assert p.payment_type == "UPI" and p.tx_id == "532791934533" and "Chq 141348" in p.remark


# ------------------------------------------------------------------ INB
def test_inb_mbs_user_example():
    p = P("DEP TFR\nINB MBS\nRKGAIKWAD604MaintNOCapril\n0010995170996 OF Mr. ROHIDAS\nKISAN GAIK" + FOOT)
    assert (p.payment_type, p.uid, p.account, p.name) == ("INB MBS", "RKGAIKWAD", "0010995170996", "ROHIDAS KISAN GAIK")
    assert p.tx_id == ""                      # an account number repeated every month is not a transaction id


def test_inb_without_mbs_and_free_text_remark():
    p = P("DEP TFR\nINB SUKUR Main Apr Jun 25\n0020321043906 OF Mr. NIRAJ\nKUMAR" + FOOT)
    assert p.payment_type == "INB" and p.remark == "SUKUR Main Apr Jun 25" and p.name == "NIRAJ KUMAR" and p.uid == ""


def test_inb_flat_in_remark_same_line():
    p = P("DEP TFR\nINB MBS F1 504 Main charges\n0030781847851 OF Mr. UMESH\nVINAYAK DEOK" + FOOT)
    assert p.remark == "F1 504 Main charges" and p.name == "UMESH VINAYAK DEOK"


# ------------------------------------------------------------------ cheques & others
def test_cheque_presented_user_example():
    p = P("CAS PRES CHQ\nChq No. 319510 UBI   MANGALAM\nSECURITY SERVICE")
    assert (p.payment_type, p.cheque_no_desc, p.bank_code, p.name, p.name_role) == ("Cheque", "319510", "UBI", "MANGALAM SECURITY SERVICE", "Payee")
    assert p.direction_hint == "Debit"


def test_cheque_presented_with_border_debris():
    p = P("CAS PRES CHQ\nChq No. 319544 ICl|_ PRAMOD\nPATIL")
    assert p.bank_code == "ICI" and p.name == "PRAMOD PATIL"


def test_cheque_presented_ocr_chg():
    assert P("CAS PRES CHQ\nChg No. 319520 HDF HDFC Ergo\nGeneral Insuran").cheque_no_desc == "319520"


def test_cheque_session_layout():
    p = P("CAS PRES CHQ\nChq 319557 Sess 6 MANGAL\nSECURITY FORCE 000048298")
    assert (p.cheque_no_desc, p.name) == ("319557", "MANGAL SECURITY FORCE") and any("000048298" in o for o in p.other)


def test_cheque_description_without_details():
    p = P("CAS PRES CHQ")
    assert p.cheque_no_desc == "" and "payee_missing" in codes(p)


def test_dr_thru_chq_with_payee():
    p = P("DR THRU CHQ\nSBI   000022MSEDCL")
    assert (p.bank_code, p.name, p.name_role) == ("SBI", "MSEDCL", "Payee")


@pytest.mark.parametrize("tail", ["000020sbi", "000029TRF", "10992356 trf to tdr"])
def test_dr_thru_chq_internal_transfer_has_no_payee(tail):
    p = P("DR THRU CHQ\nSBI   " + tail)
    assert p.name == "" and "payee_missing" in codes(p)


def test_cheque_transfer_withdrawal():
    p = P("CAS CHQ XFER WD\nCHEQUE TRANSFER TO\n0033281914633 OF Ms. SONALI\nSAKHARAM GA" + FOOT)
    assert (p.account, p.name, p.name_role) == ("0033281914633", "SONALI SAKHARAM GA", "Payee")


def test_cheque_transfer_name_on_next_line():
    p = P("CAS CHQ XFER WD\nCHEQUE TRANSFER TO\n0040951103596 OF\nMAHARASHTRA STATE ELEC" + FOOT)
    assert p.name == "MAHARASHTRA STATE ELEC"


def test_by_clearing_cheque_deposit_has_no_sender():
    p = P("BY CLEARING / CHEQUE\nICI   400229021-141342\n400002335")
    assert (p.cheque_no_desc, p.bank_code, p.name) == ("141342", "ICI", "") and "depositor_unknown" in codes(p)
    assert p.direction_hint == "Credit"


def test_by_clearing_ocr_spaces_in_micr():
    assert P("BY CLEARING / CHEQUE\nIC! 40022901 1-000096\n400002335").cheque_no_desc == "000096"


def test_credit_cheque():
    p = P("CREDIT\nChq 426941 AXS PrBr 16902")
    assert (p.cheque_no_desc, p.bank_code) == ("426941", "AXS")


def test_sweep_credit_and_debit():
    c = P("SWEEP TRF CREDT\nSWEEP DEPOSIT BY TRANSFER\n0044656714365 OF SRINIDHI\nCOOPERATIVE" + FOOT)
    assert (c.account, c.name, c.name_role, c.direction_hint) == ("0044656714365", "SRINIDHI COOPERATIVE", "Own account", "Credit")
    d = P("SWEEP TFR DR\n0044656714365" + FOOT)
    assert d.account == "0044656714365" and d.direction_hint == "Debit" and d.tx_id == ""


def test_cash_withdrawal_and_fees():
    assert P("CAS CASH CHEQUE\nCASH WITHDRAWAL BY CHQ").payment_type == "Cash Withdrawal"
    assert P("AC KEEPING FEES").payment_type == "Bank Charges"


def test_unknown_layout_goes_to_review_and_is_never_guessed():
    p = P("SOMETHING NEW\nXYZ 12345")
    assert p.payment_type == "Other" and "type_unrecognized" in codes(p) and not p.tx_id and not p.name


def test_garbled_category_line_is_repaired_by_fuzzy_match():
    p = P("DEP TEF\nIMPS/509100000001/ICI-XX422-\nRAVI K/x\n0098300000095")
    assert p.category == "DEP TFR" and p.payment_type == "IMPS"


def test_original_text_is_never_modified():
    raw = "DEP TFR\nIMP$/509100000003/ICI-XX422-\nRAVI K/501 june\n0098308162095"
    p, norm, _ = parse_description(raw)
    assert "IMP$" in raw and "IMPS/" in norm
