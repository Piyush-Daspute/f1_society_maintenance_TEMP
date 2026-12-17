import unittest

from app.bank_import.parser import parse_description


class StatementDescriptionParserTests(unittest.TestCase):
    def test_imps_preserves_and_extracts_fields(self):
        text = "IMPS/509108698990/ICI-XX422-SANJAY D/F1501Apri\n0098308162095"
        parsed = parse_description(text)
        self.assertEqual(parsed.normalized_description, text)
        self.assertEqual(parsed.transaction_type, "IMPS")
        self.assertEqual(parsed.transaction_id, "509108698990")
        self.assertEqual(parsed.remitter_name, "SANJAY D")
        self.assertEqual(parsed.possible_flat_number, "1501")

    def test_neft_extracts_candidate_reference_and_remitter(self):
        text = "NEFT*UBIN0825905*001983939274*DEVEN SHARAD BENDRE\n0099509044300"
        parsed = parse_description(text)
        self.assertEqual(parsed.transaction_type, "NEFT")
        self.assertIn("UBIN0825905", parsed.bank_identifier or "")
        self.assertEqual(parsed.remitter_name, "DEVEN SHARAD BENDRE")

    def test_upi_and_inb_examples(self):
        upi = parse_description("UPI/CR/102516515948/DAS ANIK/HDFC/chefjhingu/702")
        inb = parse_description("INB MBS\nRKGAIKWAD604MaintNOCapril\n0010995170996 OF Mr. ROHIDAS KISAN GAIK")
        self.assertEqual(upi.transaction_type, "UPI")
        self.assertEqual(upi.transaction_id, "102516515948")
        self.assertEqual(upi.remitter_name, "DAS ANIK")
        self.assertEqual(upi.possible_flat_number, "702")
        self.assertEqual(inb.transaction_type, "INB MBS")
        self.assertEqual(inb.possible_flat_number, "604")
        self.assertIn("ROHIDAS", inb.remitter_name or "")

    def test_cheque_and_unknown_format(self):
        cheque = parse_description("CAS PRES CHQ\nChq No. 319510 UBI MANGALAM SECURITY SERVICE")
        unknown = parse_description("ATM/CASH-LIKE STATEMENT TEXT")
        self.assertEqual(cheque.transaction_type, "Cheque deposit")
        self.assertEqual(cheque.transaction_id, "319510")
        self.assertEqual(unknown.transaction_type, "Other")
        self.assertEqual(unknown.parser_status, "needs_review")

    def test_original_description_is_preserved_exactly(self):
        text = "  IMPS/509108698990/ICI-XX422-SANJAY D/F1501Apri\n0098308162095  "
        parsed = parse_description(text)
        self.assertTrue(parsed.normalized_description.startswith("IMPS"))
        self.assertIn("SANJAY D", parsed.remitter_name or "")

    def test_sbi_multiline_descriptions_keep_reference_and_remitter_separate(self):
        imps = parse_description(
            "IMPS/509108698990/ICI-XX422-SANJAY D/F1501Apri\n"
            "0098308162095\nAT 16902 ANAND NAGAR, THANE\n(WEST)"
        )
        self.assertEqual(imps.transaction_id, "509108698990")
        self.assertEqual(imps.remitter_name, "SANJAY D")
        self.assertEqual(imps.bank_identifier, "ICI-XX422")
        self.assertEqual(imps.possible_flat_number, "1501")
        self.assertEqual(imps.payment_purpose, "Apri")
        self.assertTrue(imps.reference_verified)

        neft = parse_description(
            "NEFT*UBIN0825905*0019839392\n74*DEVEN SHARAD BENDRE\n"
            "0099509044300\nAT 16902 ANAND NAGAR, THANE\n(WEST)"
        )
        self.assertEqual(neft.transaction_id, "001983939274")
        self.assertEqual(neft.remitter_name, "DEVEN SHARAD BENDRE")
        self.assertNotEqual(neft.transaction_id, neft.remitter_name)
        self.assertEqual(neft.bank_identifier, "UBIN0825905")
        self.assertNotEqual(neft.transaction_id, "0099509044300")
        self.assertEqual(neft.reference_type, "candidate")
        self.assertFalse(neft.reference_verified)
        self.assertIn("transaction_reference_unverified", neft.parser_warnings)

    def test_wrapped_sbi_fields_and_uncertain_flat_candidate(self):
        imps = parse_description(
            "IMPS/509108559664/kmb-XX881-SEETALAK/F1 601 SE\n"
            "0098308162095\nAT 16902 ANAND NAGAR, THANE\n(WEST)"
        )
        self.assertEqual(imps.remitter_name, "SEETALAK")
        self.assertEqual(imps.possible_flat_number, "1601")
        self.assertEqual(imps.bank_identifier, "KMB-XX881")

        upi = parse_description(
            "UPI/CR/102516515948/DAS\nANIK/HDFC/chefjhingu/702\n"
            "0097736162097\nAT 16902 ANAND NAGAR, THANE\n(WEST)"
        )
        self.assertEqual(upi.credit_indicator, "CR")
        self.assertEqual(upi.transaction_id, "102516515948")
        self.assertEqual(upi.remitter_name, "DAS ANIK")
        self.assertEqual(upi.bank_identifier, "HDFC")
        self.assertEqual(upi.upi_identifier, "chefjhingu")
        self.assertEqual(upi.possible_flat_number, "702")
        self.assertEqual(upi.flat_match_confidence, "possible")

    def test_inb_mbs_account_holder_and_cheque_fields_are_separate(self):
        inb = parse_description(
            "INB MBS\nRKGAIKWAD604MaintNOCapril\n"
            "0010995170996 OF Mr. ROHIDAS\nKISAN GAIK\n"
            "AT 16902 ANAND NAGAR, THANE\n(WEST)"
        )
        self.assertEqual(inb.remitter_identifier, "RKGAIKWAD")
        self.assertEqual(inb.transaction_id, "0010995170996")
        self.assertFalse(inb.reference_verified)
        self.assertEqual(inb.remitter_name, "ROHIDAS KISAN GAIK")
        self.assertEqual(inb.possible_flat_number, "604")
        self.assertEqual(inb.payment_purpose, "Maintenance")

        cheque = parse_description(
            "CAS PRES CHQ\nChq No. 319510 UBI MANGALAM\nSECURITY SERVICE"
        )
        self.assertEqual(cheque.transaction_id, "319510")
        self.assertEqual(cheque.remitter_name, "MANGALAM SECURITY SERVICE")
        self.assertEqual(cheque.bank_identifier, "UBI")
        self.assertEqual(cheque.reference_type, "cheque")
        self.assertTrue(cheque.reference_verified)
