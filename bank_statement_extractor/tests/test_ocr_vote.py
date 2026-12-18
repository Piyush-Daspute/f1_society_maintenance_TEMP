from statement_extractor import ocr_vote

GOOD = "DEP TFR\nUPI/CR/524920359944/SHREE\nJI/YESB/rajugupta1/UPI\n0097738162095"
BAD = "DEP TFR\nUPI/CR/524920359944/SHREE\nJVYESB/rajugupta1/UPI\n0097738162095"
NOISY = GOOD.replace("UPI\n0097", "UP|\n0097")      # punctuation noise only


def test_unanimous_agree_ignores_harmless_noise():
    assert ocr_vote.resolve([GOOD, NOISY])[1] == "agree"


def test_majority_wins_and_runner_up_is_kept():
    text, status, runner = ocr_vote.resolve([BAD, GOOD, GOOD, GOOD])
    assert text == GOOD and status.startswith("majority") and runner == BAD


def test_only_structurally_valid_reading_is_accepted_but_labelled():
    text, status, _ = ocr_vote.resolve([BAD, GOOD, BAD.replace("JVYESB", "JYYESB")])
    assert text == GOOD and status.startswith("shape-valid")


def test_unresolved_when_no_reading_is_clean():
    _, status, _ = ocr_vote.resolve([BAD, BAD.replace("JVYESB", "JYYESB")])
    assert status == "unresolved"
