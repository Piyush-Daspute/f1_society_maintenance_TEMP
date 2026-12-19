import pytest
from statement_extractor.remark import analyze_remark


@pytest.mark.parametrize("remark,flat,conf", [
    ("F1501Apri", "501", "explicit"), ("F1 601 SE", "601", "explicit"), ("F1 204 Ap", "204", "explicit"),
    ("501 june", "501", "possible"), ("702", "702", "possible"), ("403july", "403", "possible"),
    ("RKGAIKWAD604MaintNOCapril", "604", "possible"), ("302Prasha", "302", "possible")])
def test_flat_detection(remark, flat, conf):
    r = analyze_remark(remark)
    assert (r["flat"], r["flat_confidence"]) == (flat, conf)


@pytest.mark.parametrize("remark", ["Apr Jun 25", "Shop No 3", "SHOP-2", "IMPS Tran", "UPI", "Paym", "Sess 1 39", "2025", "July 2025"])
def test_numbers_that_are_not_flats(remark):
    assert analyze_remark(remark)["flat"] == ""


def test_truncated_flat_is_not_guessed():
    r = analyze_remark("F140")
    assert r["flat"] == "" and r["notes"]


def test_purpose_and_months():
    r = analyze_remark("RKGAIKWAD604MaintNOCapril")
    assert r["purpose"] == "Maintenance, NOC" and r["months"] == ["Apr"]
    assert analyze_remark("parking property tax")["purpose"] == "Parking, Property tax"
    assert analyze_remark("FebToJunMaint")["months"] == ["Feb", "Jun"]
