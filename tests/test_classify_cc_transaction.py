"""
test_classify_cc_transaction.py
---------------------------------
Regression coverage for parsers.base._classify_cc_transaction()'s credit
keyword matching, specifically the bare "CREDIT" case.

The bare "CREDIT" keyword used to be a plain substring check (`'CREDIT' in
v`), which fires on ANY vendor name that happens to contain those six
letters anywhere -- including a legitimate bill-pay processor's own
business name. Confirmed live on a real Citi Costco Anywhere Visa
statement: a $270.02 purchase through "PaymentUs Credit Card" (paying a
third-party bill using the card) was misclassified as a statement credit
purely because "CREDIT" is a substring of "PAYMENTUSCREDITCARDOBP". That
also inflated the parser's separate "amount missing from this cardholder's
section total" placeholder by the same $270.02, since the residual is
computed against amounts actually added to the charges bucket, and the
misclassified row never landed there.

Fix: `\\bCREDIT\\b` requires a non-word character immediately before/after
-- real credit-type labels (a plain "CREDIT" line, "COSTCO CREDIT", etc.)
always have CREDIT as a properly space-separated word, so they still
match; a vendor name where CREDIT is fused into a longer unspaced token
(pdftotext commonly concatenates statement descriptors that way) never has
that boundary, so it can't match there even though the bare substring
check it replaced did.

No real client data -- fictional vendor names.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from parsers.base import _classify_cc_transaction


class ClassifyCcTransactionCreditKeywordTest(unittest.TestCase):

    def test_plain_credit_label_still_classifies_as_credit(self):
        self.assertEqual(_classify_cc_transaction('CONTOSO STORE CREDIT', 40.00), 'credit')

    def test_credit_fused_into_longer_vendor_token_is_not_a_credit(self):
        # Real-world shape: "PAYMENTUSCREDITCARDOBP 844-737-8254 AZ" -- a
        # bill-pay processor's own name, concatenated with no spaces by
        # pdftotext. This is a real purchase, not a refund.
        self.assertEqual(
            _classify_cc_transaction('CONTOSOBILLPAYCREDITCARDSVC 844-737-8254 AZ', 270.02),
            'charge')

    def test_credit_fused_into_vendor_token_negative_amount_still_credit(self):
        # A fused "CREDIT" token with a genuinely negative amount still
        # falls through to the amount-sign-only rule, same as any other
        # unrecognized negative-amount vendor -- this fix only changes
        # whether the CREDIT keyword itself fires, not the sign-based
        # fallback underneath it.
        self.assertEqual(
            _classify_cc_transaction('CONTOSOBILLPAYCREDITCARDSVC 844-737-8254 AZ', -270.02),
            'credit')

    def test_other_credit_type_phrases_unaffected(self):
        self.assertEqual(_classify_cc_transaction('WIRELESS CREDIT ADJ', 15.00), 'credit')
        self.assertEqual(_classify_cc_transaction('AMEX CREDIT BALANCE REFUND', 15.00), 'credit')

    def test_ordinary_positive_charge_still_a_charge(self):
        self.assertEqual(_classify_cc_transaction('CONTOSO COFFEE SHOP', 4.50), 'charge')


if __name__ == "__main__":
    unittest.main(verbosity=2)
