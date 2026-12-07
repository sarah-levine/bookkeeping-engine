"""
test_payroll_confirm_gating.py
-------------------------------
Regression test for a control-flow bug found 2026-12-07 while processing
Paintbox Hair Studio's payroll in adp_payroll_tipped.py: the three format
modules below guarded append_payroll_log()/append_digest_log() behind
`if _qb_confirm(...):`, so a non-interactive run (--no-prompt, or any run
with stdin not a tty -- i.e. every run in this chat) silently wrote NOTHING
to payroll_log.csv or recon_log.json, despite _qb_confirm()'s own printed
message claiming "log written, sheet update deferred."

append_payroll_log() and append_digest_log() are *designed* to always
write (status IN_PROGRESS when not confirmed, DONE when confirmed) --
see their docstrings in payroll_clients/base.py and the identical,
already-correct pattern in adp_payroll_professional.py / adp_payroll_details.py
/ adp_payroll_1099.py. Only archive_payroll_pdf() should stay gated on
confirmation.

This bug was invisible to test_payroll_end_to_end.py because every one of
its monkeypatches forces `_qb_confirm = lambda label: True` -- it only ever
exercises the confirmed path, never the --no-prompt / "later" path where
the bug actually lived. These tests isolate the gating logic itself (not
parsing) with canned parse/journal stand-ins, and check both branches:
confirmed=False must still log (as IN_PROGRESS) but must not archive;
confirmed=True must log and archive.

Run:
    python3 -m pytest tests/test_payroll_confirm_gating.py -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from payroll_clients.base import make_row

_CANNED_ROWS = [
    make_row("11/13/2026", "Wages:Test", debit=100.0),
    make_row("11/13/2026", "Bank:Test", credit=100.0, memo="Netpay"),
]


class _GatingHarness:
    """Monkeypatch a payroll format module's logging/confirm/archive seams
    and the module's own parsing/journal functions (parsing correctness is
    covered elsewhere; this only isolates the confirm-gating control flow),
    run its real run_*() entry point, and record what got called."""

    def __init__(self, mod, patches, confirmed):
        self.mod = mod
        self.calls = {"append_payroll_log": [], "append_digest_log": [], "archive_payroll_pdf": []}
        self.patches = dict(patches)
        self.patches["_qb_confirm"] = lambda label: confirmed
        self.patches["append_payroll_log"] = (
            lambda client, client_name, check_date, rows, **kw:
                self.calls["append_payroll_log"].append(kw)
        )
        self.patches["append_digest_log"] = (
            lambda client_name, check_date, **kw:
                self.calls["append_digest_log"].append(kw)
        )
        self.patches["archive_payroll_pdf"] = (
            lambda *a, **kw: self.calls["archive_payroll_pdf"].append((a, kw))
        )

    def __enter__(self):
        self._orig = {name: getattr(self.mod, name) for name in self.patches}
        for name, val in self.patches.items():
            setattr(self.mod, name, val)
        return self

    def __exit__(self, *exc):
        for name, val in self._orig.items():
            setattr(self.mod, name, val)


class AdpPayrollTippedConfirmGatingTest(unittest.TestCase):
    CFG = {
        "client_name": "Fictional Salon LLC", "payroll_key": "fictional_salon",
        "bank_account": "Checking:Fictional", "workers_comp_account": "Insurance:WC",
    }

    def _run(self, confirmed):
        import payroll_clients.adp_payroll_tipped as mod

        patches = {
            "load_config": lambda _: self.CFG,
            "extract_text": lambda p: "",
            "parse_header": lambda text: {"check_date": "11/13/2026",
                                           "pay_period_start": "10/24/2026", "pay_period_end": "11/07/2026"},
            "parse_officers": lambda lines: {"employees": [], "scorp_medical": 0.0},
            "parse_support": lambda lines: {"regular": 0.0, "overtime": 0.0, "tips": 0.0},
            "parse_company_totals": lambda text: {"scorp_medical": 0.0, "net_pay": 100.0,
                                                    "total_taxes": 0.0, "employer_taxes": 0.0},
            "parse_1099": lambda lines: 0.0,
            "resolve_pay_by_pay": lambda override, liability_text, cfg: (0.0, None),
            "_build_journal": lambda *a, **k: _CANNED_ROWS,
        }
        with _GatingHarness(mod, patches, confirmed) as h:
            mod.run_adp_payroll_tipped(["fake_payroll.pdf"], "unused.json")
        return h.calls

    def test_not_confirmed_still_logs_but_does_not_archive(self):
        calls = self._run(confirmed=False)
        self.assertEqual(len(calls["append_payroll_log"]), 1,
                          "run_adp_payroll_tipped did not call append_payroll_log when not confirmed")
        self.assertEqual(calls["append_payroll_log"][0].get("confirmed"), False)
        self.assertEqual(len(calls["append_digest_log"]), 1)
        self.assertEqual(calls["append_digest_log"][0].get("confirmed"), False)
        self.assertEqual(calls["archive_payroll_pdf"], [],
                          "archive_payroll_pdf should not run until QB entry is confirmed")

    def test_confirmed_logs_and_archives(self):
        calls = self._run(confirmed=True)
        self.assertEqual(len(calls["append_payroll_log"]), 1)
        self.assertEqual(calls["append_payroll_log"][0].get("confirmed"), True)
        self.assertEqual(len(calls["archive_payroll_pdf"]), 1)


class AdpPayrollDepartmentsConfirmGatingTest(unittest.TestCase):
    CFG = {
        "client_name": "Fictional Appliance Co", "payroll_key": "fictional_appliance",
        "bank_account": "Checking:Fictional",
        "departments": {
            "100": {"regular_account": "Wages:Service"},
            "400": {"regular_account": "Wages:Office"},
            "600": {"gross_account": "Wages:Officers"},
            "700": {"gross_account": "Wages:SVW", "contractor_name": "Fictional Contractor"},
        },
        "employer_tax_account": "Tax:Employer",
        "health_insurance_account": "Insurance:Health",
    }

    def _run(self, confirmed):
        import payroll_clients.adp_payroll_departments as mod

        patches = {
            "load_config": lambda _: self.CFG,
            "extract_text": lambda p: "",
            "verify_same_check_date": lambda pdfs: "11/13/2026",
        }
        with _GatingHarness(mod, patches, confirmed) as h:
            mod.run_adp_payroll_departments(["fake_details.pdf", "fake_liability.pdf"], "unused.json")
        return h.calls

    def test_not_confirmed_still_logs_but_does_not_archive(self):
        calls = self._run(confirmed=False)
        self.assertEqual(len(calls["append_payroll_log"]), 1,
                          "run_adp_payroll_departments did not call append_payroll_log when not confirmed")
        self.assertEqual(calls["append_payroll_log"][0].get("confirmed"), False)
        self.assertEqual(len(calls["append_digest_log"]), 1)
        self.assertEqual(calls["append_digest_log"][0].get("confirmed"), False)
        self.assertEqual(calls["archive_payroll_pdf"], [])

    def test_confirmed_logs_and_archives(self):
        calls = self._run(confirmed=True)
        self.assertEqual(len(calls["append_payroll_log"]), 1)
        self.assertEqual(calls["append_payroll_log"][0].get("confirmed"), True)
        self.assertEqual(len(calls["archive_payroll_pdf"]), 1)


class SquarePayrollConfirmGatingTest(unittest.TestCase):
    CFG = {
        "client_name": "Fictional Studio Inc", "payroll_key": "fictional_studio",
        "payroll_bank_account": "Checking:Fictional",
        "wages_account": "Wages:Fictional", "employer_tax_account": "Tax:Employer",
    }
    PARSED = {
        "pay": 100.0, "employer_taxes": 0.0, "net_pay": 100.0,
        "ee_irs": 0.0, "ee_edd": 0.0, "er_irs": 0.0, "er_ui_ett": 0.0,
        "deductions": 0.0, "reimbursements": 0.0, "ee_benefits": 0.0, "er_benefits": 0.0,
        "check_date": "11/13/2026",
    }

    def _run(self, confirmed):
        import payroll_clients.square_payroll as mod

        patches = {
            "load_config": lambda _: self.CFG,
            "parse_workbook": lambda p: self.PARSED,
            "_build_journal": lambda *a, **k: _CANNED_ROWS,
        }
        with _GatingHarness(mod, patches, confirmed) as h:
            mod.run_square_payroll(["fake_totals.xlsx"], "unused.json")
        return h.calls

    def test_not_confirmed_still_logs_but_does_not_archive(self):
        calls = self._run(confirmed=False)
        self.assertEqual(len(calls["append_payroll_log"]), 1,
                          "run_square_payroll did not call append_payroll_log when not confirmed")
        self.assertEqual(calls["append_payroll_log"][0].get("confirmed"), False)
        self.assertEqual(len(calls["append_digest_log"]), 1)
        self.assertEqual(calls["append_digest_log"][0].get("confirmed"), False)
        self.assertEqual(calls["archive_payroll_pdf"], [])

    def test_confirmed_logs_and_archives(self):
        calls = self._run(confirmed=True)
        self.assertEqual(len(calls["append_payroll_log"]), 1)
        self.assertEqual(calls["append_payroll_log"][0].get("confirmed"), True)
        self.assertEqual(len(calls["archive_payroll_pdf"]), 1)


if __name__ == "__main__":
    unittest.main()
