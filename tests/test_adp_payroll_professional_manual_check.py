"""
test_adp_payroll_professional_manual_check.py
------------------------------------------------
Regression coverage for adp_payroll_professional.py's manual-check handling.

An ADP Payroll Details PDF marks each employee's pay line either
"DirectDeposit/Checking/AccountNo:..." or "ManualCheck/CheckNo:NNNN" --
before this fix, parse_company_totals()'s net_pay total lumped both
together into a single "NET PAY" journal credit row, and bank_cash_out()
(see payroll_clients/base.py) summed that whole row as if it were all cash
ADP would pull via its FSDD direct-deposit batch on the check date.

A manual check doesn't clear that way -- it's a numbered paper check that
clears on its own schedule, so it never shows up in the checking
statement's ADP WAGE PAY debit on the check date. The logged bank_credit
was overstated by exactly the manual check's amount, which would have
broken Mode C's payroll<->checking tie-out the moment that statement was
reconciled. Caught live reconciling a real MP Cheng DDS Inc payroll run:
one employee paid by manual check #4578 ($470.64) inflated bank_credit
from the true $24,992.94 to $25,463.58.

Verified against the real fixture that surfaced this (a real MP Cheng
11/6/26 Payroll Details PDF, not committed here -- private client data):
before this fix bank_credit logged as $25,463.58; after, $24,992.94,
matching the Payroll Liability PDF's own "Total Cash Required" figure.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from payroll_clients.adp_payroll_professional import parse_manual_checks, _build_journal
from payroll_clients.base import bank_cash_out


class ParseManualChecksTest(unittest.TestCase):

    def test_extracts_employee_check_no_and_amount(self):
        lines = [
            "Employee:Doe,JaneA SSN:xxx-xx-1111",
            "Regular 8.00 640.00 FEDFIT 112.08 470.64 FEDSOCSEC-ER 39.68",
            "CheckDate:11/06/2026/ManualCheck/CheckNo:4578 $470.64",
        ]
        result = parse_manual_checks(lines)
        self.assertEqual(result, [{"employee": "Doe,JaneA", "check_no": "4578", "amount": 470.64}])

    def test_direct_deposit_employees_are_not_included(self):
        lines = [
            "Employee:Roe,JohnB SSN:xxx-xx-2222",
            "Regular 40.00 2,000.00",
            "CheckDate:11/06/2026/DirectDeposit/Checking/AccountNo:XXXXX1234 $1,815.98",
        ]
        self.assertEqual(parse_manual_checks(lines), [])

    def test_multiple_manual_checks_across_employees(self):
        lines = [
            "Employee:Doe,JaneA SSN:xxx-xx-1111",
            "CheckDate:11/06/2026/ManualCheck/CheckNo:4578 $470.64",
            "Employee:Smith,SamS SSN:xxx-xx-3333",
            "CheckDate:11/06/2026/ManualCheck/CheckNo:4579 $582.72",
        ]
        result = parse_manual_checks(lines)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["check_no"], "4578")
        self.assertEqual(result[1]["check_no"], "4579")
        # A surname starting with "S" must not break the employee-name capture
        # (an earlier, stricter regex elsewhere in this module stops at the
        # first "S" it sees) -- confirms the non-greedy "up to SSN:" pattern.
        self.assertEqual(result[1]["employee"], "Smith,SamS")

    def test_no_manual_checks_returns_empty_list(self):
        lines = ["Employee:Roe,JohnB SSN:xxx-xx-2222",
                 "CheckDate:11/06/2026/DirectDeposit/Checking/AccountNo:XXXXX1234 $1,815.98"]
        self.assertEqual(parse_manual_checks(lines), [])


class BuildJournalManualCheckSplitTest(unittest.TestCase):

    def _cfg(self):
        return {
            "departments": {
                "001": {"gross_account": "Officers Comp"},
                "002": {"regular_account": "Admin Wages", "overtime_account": "Admin OT",
                        "travel_account": "Admin Wages"},
                "005": {"base_fee_account": "Outside Services", "remainder_account": "Outside Services",
                        "base_fee": 45.0},
            },
            "employer_tax_account": "Employer Taxes",
            "employer_401k_account": "401k Employer Match",
            "payable_401k_account": "401k Payable",
            "bank_account": "BANK",
        }

    def _admin(self):
        return {"regular": 0.0, "overtime": 0.0, "sick": 0.0, "travel": 0.0, "other": 0.0, "other_labels": []}

    def test_manual_check_gets_its_own_credit_row_not_lumped_into_net_pay(self):
        totals = {"net_pay": 1110.64, "total_taxes": 100.0, "deductions_401k": 0.0,
                  "employer_taxes": 50.0, "employer_401k_match": 0.0, "loan_deductions": 0.0}
        manual_checks = [{"employee": "Doe,JaneA", "check_no": "4578", "amount": 470.64}]
        rows = _build_journal(self._cfg(), [], self._admin(), 0.0, totals, "11/6/2026",
                              manual_checks=manual_checks)

        net_pay_rows = [r for r in rows if r["Memo"] == "NET PAY"]
        manual_rows  = [r for r in rows if "Manual Check" in r["Memo"]]
        self.assertEqual(len(net_pay_rows), 1)
        self.assertEqual(net_pay_rows[0]["Credit"], "640.00")  # 1110.64 - 470.64
        self.assertEqual(len(manual_rows), 1)
        self.assertEqual(manual_rows[0]["Credit"], "470.64")
        self.assertEqual(manual_rows[0]["Name"], "Doe,JaneA")
        self.assertIn("4578", manual_rows[0]["Memo"])

        # Splitting into two rows must not change the combined credited total.
        combined = float(net_pay_rows[0]["Credit"]) + float(manual_rows[0]["Credit"])
        self.assertAlmostEqual(combined, totals["net_pay"], places=2)

    def test_no_manual_checks_keeps_single_net_pay_row(self):
        totals = {"net_pay": 1815.98, "total_taxes": 100.0, "deductions_401k": 0.0,
                  "employer_taxes": 50.0, "employer_401k_match": 0.0, "loan_deductions": 0.0}
        rows = _build_journal(self._cfg(), [], self._admin(), 0.0, totals, "11/6/2026")
        net_pay_rows = [r for r in rows if r["Memo"] == "NET PAY"]
        self.assertEqual(len(net_pay_rows), 1)
        self.assertEqual(net_pay_rows[0]["Credit"], "1815.98")
        self.assertEqual([r for r in rows if "Manual Check" in r["Memo"]], [])

    def test_bank_cash_out_excludes_the_manual_check_row(self):
        totals = {"net_pay": 1110.64, "total_taxes": 100.0, "deductions_401k": 0.0,
                  "employer_taxes": 50.0, "employer_401k_match": 0.0, "loan_deductions": 0.0}
        manual_checks = [{"employee": "Doe,JaneA", "check_no": "4578", "amount": 470.64}]
        rows = _build_journal(self._cfg(), [], self._admin(), 0.0, totals, "11/6/2026",
                              manual_checks=manual_checks)
        net_taxes = round(totals["total_taxes"] + totals["employer_taxes"], 2)
        # Real cash ADP will pull via FSDD + taxes -- the manual check's
        # $470.64 must NOT be counted.
        self.assertEqual(bank_cash_out(rows, "BANK"), round(640.00 + net_taxes, 2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
