import sys
import re
import os
import json
from pathlib import Path
from decimal import Decimal
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

try:
    import fitz
    from PIL import Image
    import io as _io
    _CHECK_IMAGE_LIBS_AVAILABLE = True
except ImportError:
    _CHECK_IMAGE_LIBS_AVAILABLE = False

# OCR_AVAILABLE additionally requires pytesseract — kept as its own try/except
# (rather than folded into the block above) so the Vision check-payee path
# can run without pytesseract installed at all: it only needs fitz/PIL to
# open the PDF and convert check images, never pytesseract.
try:
    import pytesseract
    OCR_AVAILABLE = _CHECK_IMAGE_LIBS_AVAILABLE
except ImportError:
    OCR_AVAILABLE = False

from parsers.base import (
    StatementParser, _registry, KNOWN_CLIENTS, CLIENT_CANONICAL,
    _classify_cc_transaction, _is_known_cc_network_payment, contains_label,
)
from parsers.row_schema import TransactionRow
from parsers.report import *
from parsers.report import (
    _safe_date_key, _report_header, _summary_block, _balance_check, _is_balanced,
    _payments_section, _credits_section, _individual_section,
    _deposits_section, _checks_section, _adp_section,
    _cc_payments_section, _add_missing_row, _charges_section
)

class BankOfAmericaCreditCardParser(StatementParser):
    """
    Bank of America Business Credit Card.
    """
    statement_type = "Bank of America Business Credit Card"

    def __init__(self, pdf_path, client_name=None):
        super().__init__(pdf_path, client_name)
        self.previous_balance = None
        self.new_balance = None
        self.closing_date = None
        self.payments = []
        self.credits = []
        self.charges = []
        self.finance_charge = None
        self.total_payments = Decimal('0')
        self.fees = Decimal('0')

    def parse(self):
        lines = self.text.split('\n')

        # Extract statement start/closing year from period line e.g.
        # "December 07, 2025 - January 06, 2026"
        self.statement_year = 2026  # default (closing year)
        self.statement_start_year = 2026  # default (opening year)
        for line in lines:
            m = re.search(r'(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d+,\s+(\d{4})\s*-\s*(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d+,\s+(\d{4})', line)
            if m:
                self.statement_start_year = int(m.group(2))
                self.statement_year = int(m.group(3))
                break

        # Extract closing date from "Statement Closing Date ........ MM/DD/YY"
        for line in lines:
            m = re.search(r'Statement\s+Closing\s+Date[\s.]+(\d{2}/\d{2}/\d{2,4})', line, re.IGNORECASE)
            if m:
                self.closing_date = m.group(1)
                break

        for line in lines:
            if contains_label(line, 'Previous Balance') and self.previous_balance is None:
                # Search for amount after "Previous Balance" keyword specifically.
                # Must capture optional leading minus sign so credit balances (e.g. -$91.13) are negative.
                m = re.search(r'Previous\s+Balance\s*[.$]*\s*(-?)\$?([\d,]+\.\d{2})', line)
                if not m:
                    m = re.search(r'Previous\s+Balance.*?(-?)\$([\d,]+\.\d{2})', line)
                if m:
                    sign = -1 if m.group(1) == '-' else 1
                    self.previous_balance = sign * Decimal(m.group(2).replace(',', ''))
            if contains_label(line, 'New Balance Total') and self.new_balance is None:
                # Search for amount after "New Balance Total" keyword specifically.
                # Capture optional leading minus sign for credit balances.
                m = re.search(r'New\s+Balance\s+Total\s*[.$]*\s*(-?)\$?([\d,]+\.\d{2})', line)
                if not m:
                    m = re.search(r'New\s+Balance\s+Total.*?(-?)\$([\d,]+\.\d{2})', line)
                if m:
                    sign = -1 if m.group(1) == '-' else 1
                    self.new_balance = sign * Decimal(m.group(2).replace(',', ''))

        rows = self._extract_rows(lines)
        self._rows_to_legacy_shape(rows)

        for line in lines:
            if 'PURCHASE *FINANCE CHARGE*' in line:
                m = re.search(r'([\d,]+\.\d{2})$', line)
                if m:
                    self.finance_charge = Decimal(m.group(1).replace(',', ''))
            if contains_label(line, 'LATE PAYMENT FEE') or contains_label(line, 'RETURNED PAYMENT FEE') or contains_label(line, 'ANNUAL FEE'):
                m = re.search(r'([\d,]+\.\d{2})$', line)
                if m:
                    self.fees += Decimal(m.group(1).replace(',', ''))

        # Set total_payments now so _tied_out() works correctly before generate_report()
        self.total_payments = sum(Decimal(str(p['amount'])) for p in self.payments)

    def _extract_rows(self, lines):
        """Extract stage (see parsers/row_schema.py): raw statement text ->
        list[TransactionRow]. Classification here is a hybrid of two shapes
        seen in prior migrations: which SECTION a line falls in
        (in_payments/in_charges/in_credits_section, toggled by section-
        header text markers as the loop scans — extraction-native, no
        vendor-text inspection needed, similar in spirit to Wells Fargo
        Checking's dynamic column tracking but signaled by headers instead
        of column position) is the first-level split; within the payments/
        credits section, _classify_cc_transaction() (the same shared
        classifier Chase and Capital One already use) decides payment vs.
        genuine credit — classifier-entangled, same as Chase, so it can't
        be deferred to the adapter without already knowing the type.

        In the charges section, a line whose description contains
        'FINANCE CHARGE' is skipped entirely (no row) — finance charges are
        captured separately by the loop below, in parse(). Every other
        charges-section line becomes type='debit' with NO sign forcing:
        self.charges has a genuinely mixed sign convention today (unlike
        every other parser migrated so far — self.payments/self.credits
        always store abs(amount), but self.charges stores the raw signed
        regex match untouched). Forcing it negative here and abs()-ing it
        back in the adapter would silently flip a genuinely negative charge
        (e.g. an in-section merchant adjustment) positive, corrupting data
        — so the row carries the exact raw signed amount, and the adapter
        passes it through unchanged."""
        rows = []
        cfg = _registry.get_config(self.client_name) or {}
        # Some BofA statements present a separate credits section keyed by a
        # specific account ending (config: bofa_credits_account); generic
        # statements have no such section.
        credits_acct = str(cfg.get('bofa_credits_account') or '')
        in_payments = False
        in_charges = False
        in_credits_section = False

        for i, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue

            if 'Payments and Other Credits' in stripped and 'PERIOD' not in stripped:
                if credits_acct and credits_acct in ''.join(lines[max(0, i - 2):i + 1]):
                    in_credits_section = True
                    in_payments = False
                    in_charges = False
                else:
                    in_payments = True
                    in_credits_section = False
                    in_charges = False
                continue

            if 'Purchases and Other Charges' in stripped and 'PERIOD' not in stripped:
                in_charges = True
                in_payments = False
                in_credits_section = False
                continue

            if 'TOTAL PAYMENTS' in stripped or 'TOTAL PURCHASES' in stripped or 'TOTAL FINANCE' in stripped or 'Finance Charge Calculation' in stripped:
                in_payments = False
                in_charges = False
                in_credits_section = False
                continue

            if in_payments or in_charges or in_credits_section:
                m = re.match(
                    r'\s*(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+(.+?)\s{2,}(\d{20,})\s+([-]?\s*[\d,]+\.\d{2})\s*$',
                    line)
                if m:
                    post_date = m.group(1)
                    description = m.group(3).strip()
                    amount_str = m.group(5).replace(',', '').replace(' ', '')
                    # Derive year from statement period. Only apply the Nov/Dec ->
                    # prior-year adjustment when the statement itself crosses a
                    # calendar year boundary (e.g. "December 07, 2025 - January 06,
                    # 2026"); a same-year cycle that happens to end in Nov/Dec (e.g.
                    # "October 07, 2026 - November 06, 2026") must NOT be shifted.
                    month = int(post_date.split('/')[0])
                    start_yr = getattr(self, 'statement_start_year', self.statement_year)
                    crosses_year = start_yr != self.statement_year
                    if hasattr(self, 'statement_year'):
                        yr = start_yr if (crosses_year and month >= 11) else self.statement_year
                    else:
                        yr = 2026  # fallback
                    year_2d = str(yr)[-2:]
                    full_date = f"{post_date}/{year_2d}"
                    try:
                        amount = Decimal(amount_str)
                        if in_payments or in_credits_section:
                            txn_type = _classify_cc_transaction(description, amount)
                            if txn_type == 'credit':
                                # A bare (no PAYMENT/PYMT/AUTOPAY) "...FROM
                                # CHK <number>" credit is a check-based
                                # credit -- confirmed directly by the
                                # client on a real statement. Surface the
                                # check number in the displayed
                                # description instead of the raw,
                                # sometimes OCR-garbled vendor text (e.g.
                                # "ONLINE/MOBILE RECURRING F ROM CHK 1542"
                                # -> "Check #1542").
                                chk_m = re.search(r'CHK\s*(\d+)', description, re.IGNORECASE)
                                vendor_display = f"Check #{chk_m.group(1)}" if chk_m else description
                                rows.append(TransactionRow(
                                    date=full_date, vendor=vendor_display, raw_description=description,
                                    amount=abs(amount), type='credit',
                                ))
                            else:
                                rows.append(TransactionRow(
                                    date=full_date, vendor=description, raw_description=description,
                                    amount=abs(amount), type='payment',
                                ))
                        elif 'FINANCE CHARGE' in description.upper():
                            pass  # captured separately as self.finance_charge
                        else:
                            rows.append(TransactionRow(
                                date=full_date, vendor=description, raw_description=description,
                                amount=amount, type='debit',
                            ))
                    except Exception as _txn_err:
                        print(f"  ⚠ CC parser skipped line (parse error): {_txn_err!r} — {line[:80]!r}")
        return rows

    def _rows_to_legacy_shape(self, rows):
        """Adapter: list[TransactionRow] -> self.payments/self.credits/
        self.charges in their existing dict shapes. 'debit' rows (charges)
        pass their amount through exactly as stored on the row — no abs(),
        no negation — preserving self.charges' mixed sign convention."""
        for row in rows:
            if row.type == 'payment':
                self.payments.append({'date': row.date, 'description': 'PAYMENT - THANK YOU', 'amount': row.amount})
            elif row.type == 'credit':
                self.credits.append({'date': row.date, 'description': row.vendor, 'amount': row.amount})
            else:  # 'debit'
                self.charges.append({'date': row.date, 'vendor': row.vendor, 'amount': row.amount})

    def generate_report(self):
        aggregated = self._aggregate_by_vendor(self.charges, date_fmt='%m/%d/%y')
        total_charges = sum(r['amount'] for r in aggregated)
        total_payments = sum(p["amount"] for p in self.payments)
        self.total_payments = total_payments
        # Normalize and aggregate credits the same way charges are handled.
        credits_for_agg = [{'date': c['date'], 'vendor': c['description'],
                            'amount': c['amount']} for c in self.credits]
        aggregated_credits = self._aggregate_by_vendor(credits_for_agg, date_fmt='%m/%d/%y')
        total_credits = sum(c['amount'] for c in aggregated_credits)
        statement_charges = None
        if self.new_balance is not None and self.previous_balance is not None:
            statement_charges = (self.new_balance - self.previous_balance
                                 + total_payments + total_credits
                                 - (self.finance_charge or Decimal('0')))
        aggregated, total_charges = _add_missing_row(aggregated, total_charges, statement_charges)

        report = _report_header(self.statement_type, self.client_name,
                                     statement_date=self.closing_date)
        summary_rows = [
            ('Previous Balance',  self.previous_balance),
            ('Payments',          total_payments),
            ('Credits / Returns', total_credits if total_credits else None),
            ('Purchases',         total_charges),
            ('Finance Charges',   self.finance_charge if self.finance_charge else None),
            ('New Balance',       self.new_balance),
        ]
        report += _summary_block(summary_rows)

        if self.previous_balance is not None and self.new_balance is not None:
            calc = (self.previous_balance - total_payments - total_credits
                    + total_charges + (self.finance_charge or Decimal('0')))
            ok = _is_balanced(calc, self.new_balance)
            report += _balance_check(ok, calc)

        if self.payments:
            report += _payments_section(self.payments, total_payments)
        if aggregated_credits:
            report += _deposits_section(aggregated_credits, total_credits,
                                        title='CREDITS / RETURNS')
        report += _charges_section(aggregated, total_charges)
        return report

    def _extract_period(self):
        m = re.search(r'(\w+ \d+, \d{4})\s*-\s*(\w+ \d+, \d{4})', self.text)
        if m:
            return f"{m.group(1)} - {m.group(2)}"
        return "Unknown Period"


# ═══════════════════════════════════════════════════════════════════════════════
# CHECKING ACCOUNT PARSERS (BofA)
# ═══════════════════════════════════════════════════════════════════════════════


class BankOfAmericaCheckingParser(StatementParser):
    """
    Bank of America Business Checking.
    Includes OCR-based check payee extraction when PyMuPDF + pytesseract are available.
    """
    statement_type = "Bank of America Business Checking"

    def __init__(self, pdf_path, client_name=None):
        super().__init__(pdf_path, client_name)
        self.beginning_balance = None
        self.ending_balance = None
        self.credits = []
        self.debits = []
        self.checks = []
        self.service_fees = Decimal('0')
        self.service_fee_items = []
        self.closing_date = None
        self.credit_card_payments = []

    def _detect_client(self):
        lines = self.text.split('\n')
        for i, line in enumerate(lines[:30]):
            if re.search(r'^[A-Z\s,\.]+(?:INC|LLC|CORP)[\s\.]*$', line.strip()) and len(line.strip()) > 10:
                potential = line.strip().rstrip('.,')
                if 'BANK OF AMERICA' not in potential and 'PREFERRED REWARDS' not in potential:
                    if potential in KNOWN_CLIENTS:
                        return CLIENT_CANONICAL.get(potential, potential)
        return super()._detect_client()

    def parse(self):
        lines = self.text.split('\n')

        self.closing_date = self._extract_closing_date()

        for line in lines:
            if contains_label(line, 'Beginning balance on') and self.beginning_balance is None:
                m = re.search(r'\$?([\d,]+\.\d{2})', line)
                if m:
                    self.beginning_balance = Decimal(m.group(1).replace(',', ''))
            if contains_label(line, 'Ending balance on') and self.ending_balance is None:
                m = re.search(r'\$?([\d,]+\.\d{2})', line)
                if m:
                    self.ending_balance = Decimal(m.group(1).replace(',', ''))

        rows = self._extract_rows(lines)
        self._rows_to_legacy_shape(rows)

    def _extract_rows(self, lines):
        """Extract stage (see parsers/row_schema.py): raw statement text ->
        list[TransactionRow]. Single, structurally unchanged pass (section
        state, continuation-line accumulation, and check parsing all stay
        together) — every section-transition and closing marker flushes
        the currently-pending transaction using the state *as it was
        before* this line's transition, and that exact ordering (flush,
        then reset the flags) must be preserved.

        save_transaction() is now a local closure building TransactionRow
        objects instead of appending to self.credits/self.debits directly
        — credit vs. debit is still decided purely by which state flag was
        true at call time (a structural signal), matching the original
        _save_transaction() method exactly (now removed, dead after this
        change). Checks are appended immediately per matched line (no
        continuation, no save_transaction) — vendor holds the check number
        (payee is always blank at parse time, filled in later by
        extract_check_payees(), out of scope), same repurposing precedent
        as Citi Checking/Wells Fargo Checking.

        No amount is ever sign-forced here, matching the original: every
        row carries the raw signed Decimal exactly as the regex captured
        it — this parser family (confirmed already for
        BankOfAmericaCreditCardParser's charges bucket) never normalizes to
        a uniform positive convention."""
        rows = []

        def save_transaction(date, desc, amount, in_deposits, in_withdrawals):
            if in_deposits:
                rows.append(TransactionRow(
                    date=date, vendor=desc, raw_description=desc,
                    amount=amount, type='credit',
                ))
            elif in_withdrawals:
                rows.append(TransactionRow(
                    date=date, vendor=desc, raw_description=desc,
                    amount=amount, type='debit',
                ))

        in_deposits = False
        in_withdrawals = False
        in_checks = False
        in_service_fees = False
        current_date = current_desc = current_amount = None

        for i, line in enumerate(lines):
            if not line.strip():
                continue

            if line.strip().startswith('Deposits and other credits') and 'Total' not in line and not re.search(r'\$?[\d,]+\.\d{2}\s*$', line):
                if current_date and current_desc and current_amount is not None:
                    save_transaction(current_date, current_desc, current_amount,
                                     in_deposits, in_withdrawals)
                current_date = current_desc = current_amount = None
                in_deposits, in_withdrawals, in_checks = True, False, False
                continue

            if line.strip().startswith('Withdrawals and other debits') and 'Total' not in line:
                if current_date and current_desc and current_amount is not None:
                    save_transaction(current_date, current_desc, current_amount,
                                     in_deposits, in_withdrawals)
                current_date = current_desc = current_amount = None
                in_deposits, in_withdrawals, in_checks = False, True, False
                continue

            if line.strip() == 'Checks' or (line.strip().startswith('Date') and 'Check #' in line):
                if current_date and current_desc and current_amount is not None:
                    save_transaction(current_date, current_desc, current_amount,
                                     in_deposits, in_withdrawals)
                current_date = current_desc = current_amount = None
                in_deposits, in_withdrawals, in_checks = False, False, True
                continue

            if any(x in line for x in ['Total deposits', 'Total withdrawals', 'Total checks',
                                        'Daily ledger balances']):
                if current_date and current_desc and current_amount is not None:
                    save_transaction(current_date, current_desc, current_amount,
                                     in_deposits, in_withdrawals)
                current_date = current_desc = current_amount = None
                in_deposits = in_withdrawals = in_checks = False
                continue

            # Capture total service fees line e.g. 'Total service fees -$8.00'
            if contains_label(line, 'Total service fees'):
                m = re.search(r'-\$?([\d,]+\.\d{2})', line)
                if m:
                    self.service_fees = Decimal(m.group(1).replace(',', ''))
                in_deposits = in_withdrawals = in_checks = in_service_fees = False
                continue

            # The real section header is a standalone "Service fees" line.
            # The account-summary block near the top of the statement also
            # has a "Service fees      -6.00   Average ledger balance: ..."
            # line -- contains_label() alone matched that too, flipping
            # in_service_fees on far too early (no 'Total' on that line
            # either) and sweeping up every transaction between there and
            # the real "Total service fees" line as a bogus fee item.
            if line.strip() == 'Service fees':
                if current_date and current_desc and current_amount is not None:
                    save_transaction(current_date, current_desc, current_amount,
                                     in_deposits, in_withdrawals)
                current_date = current_desc = current_amount = None
                in_deposits, in_withdrawals, in_checks, in_service_fees = False, False, False, True
                continue

            if line.strip().startswith('Date') and 'Description' in line:
                continue
            if contains_label(line, 'Subtotal for card account') or contains_label(line, 'Card account #'):
                continue

            if in_deposits or in_withdrawals:
                dm = re.match(r'^(\d{2}/\d{2}/\d{2})\s+(.+)', line)
                if dm:
                    if current_date and current_desc and current_amount is not None:
                        save_transaction(current_date, current_desc, current_amount,
                                         in_deposits, in_withdrawals)
                    current_date = dm.group(1)
                    rest = dm.group(2).strip()
                    am = re.search(r'([-]?[\d,]+\.\d{2})$', rest)
                    if am:
                        current_amount = Decimal(am.group(1).replace(',', ''))
                        current_desc = rest[:am.start()].strip()
                        for pat in [r'\s+DES:.*$', r'\s+ID:.*$', r'\s+INDN:.*$',
                                    r'\s+Confirmation#.*$', r'\s+Page\s+\d+\s+of\s+\d+.*$']:
                            current_desc = re.sub(pat, '', current_desc, flags=re.IGNORECASE)
                        current_desc = current_desc.strip()
                    else:
                        current_desc = rest
                        current_amount = None
                else:
                    skip = ['continued on the next page', 'Your checking account', 'Account #',
                            'Available in English', 'Make bank transfers', 'Use our app',
                            'international wires', 'Scan the code', 'When you use the QRC',
                            'Mobile Banking requires', 'Message and data rates',
                            'Fees or other costs', 'bofa.com', 'bankofamerica.com']
                    if any(s in line for s in skip):
                        continue
                    if re.search(r'^Page\s+\d+\s+of\s+\d+', line.strip()):
                        continue
                    if re.search(r'Account\s*#\s*\d', line):
                        continue
                    if self.client_name and self.client_name in line:
                        continue
                    if current_amount is None:
                        am = re.search(r'([-]?[\d,]+\.\d{2})$', line)
                        if am:
                            current_amount = Decimal(am.group(1).replace(',', ''))
                            extra = line[:am.start()].strip()
                            if extra and not extra.startswith('ID:'):
                                current_desc = (current_desc or '') + ' ' + extra
                    else:
                        if not line.strip().startswith('ID:'):
                            current_desc = (current_desc or '') + ' ' + line.strip()

            if in_checks:
                # Two-column layout: "03/18/26 -2,087.00 03/23/26 1242* -380.00"
                # or single: "03/05/26 1239 -380.00"
                check_pat = r'(\d{2}/\d{2}/\d{2})\s+(\d+\*?)?\s*([-]?[\d,]+\.\d{2})'
                for match in re.findall(check_pat, line):
                    date_c, chk_num, amt = match
                    check_num = chk_num.rstrip('*') if chk_num else ''
                    rows.append(TransactionRow(
                        date=date_c, vendor=check_num, raw_description=check_num,
                        amount=Decimal(amt.replace(',', '')), type='check',
                    ))

            if in_service_fees:
                # Each fee is self-contained on one line, e.g. "09/23/26
                # External transfer fee - 3 Day -    09/22/2026   -1.00" —
                # no continuation lines, unlike deposits/withdrawals. Stored
                # separately from self.debits (never fed through
                # _rows_to_legacy_shape) so the report can show these
                # individually without double-counting them against
                # self.service_fees, which already drives the balance math.
                fm = re.match(r'^(\d{2}/\d{2}/\d{2})\s+(.+?)\s+([-]?[\d,]+\.\d{2})\s*$', line.strip())
                if fm:
                    self.service_fee_items.append({
                        'date': fm.group(1),
                        'vendor': fm.group(2).strip(),
                        'amount': Decimal(fm.group(3).replace(',', '')),
                    })

        return rows

    def _rows_to_legacy_shape(self, rows):
        """Adapter: list[TransactionRow] -> self.credits/self.debits/
        self.checks in their existing dict shapes. No sign forcing — every
        amount passes through exactly as stored on the row."""
        for row in rows:
            if row.type == 'credit':
                self.credits.append({'date': row.date, 'vendor': row.vendor, 'amount': row.amount})
            elif row.type == 'debit':
                self.debits.append({'date': row.date, 'vendor': row.vendor, 'amount': row.amount})
            else:  # 'check'
                self.checks.append({
                    'date': row.date,
                    'check_number': row.vendor,
                    'amount': row.amount,
                    'payee': '',
                })

    def extract_check_payees(self, check_payee_map=None, check_date_map=None):
        """Apply check payee/date maps and optionally use OCR to extract payee names."""
        if check_payee_map is None:
            check_payee_map = {}
        if check_date_map is None:
            check_date_map = {}

        # Apply payee and date maps — match by check number, or fall back to post date as key
        for check in self.checks:
            check_num = check.get('check_number', '')
            post_date = check.get('date', '')
            key = check_num if check_num else post_date
            if key and key in check_payee_map:
                check['payee'] = check_payee_map[key]
            elif post_date in check_payee_map:
                check['payee'] = check_payee_map[post_date]
            # Override date with check-written date if provided
            if check_num and check_num in check_date_map:
                check['check_date'] = check_date_map[check_num]
            elif post_date in check_date_map:
                check['check_date'] = check_date_map[post_date]

        # Amount-based payee inference — a client-config fallback for
        # recurring same-amount checks (e.g. a fixed monthly rent or
        # janitorial invoice), checked BEFORE any image extraction so a
        # match skips the paid Vision call and the unreliable OCR path
        # entirely. This is a guess, not a verified read of the check
        # image: it fires only when exactly one configured amount matches
        # exactly (string-keyed on the formatted decimal, e.g. "380.00"),
        # so an ambiguous or stale rule degrades to silently not matching
        # rather than ever picking the wrong one of two candidates. A rule
        # is a standing, until-told-otherwise assumption the user set up
        # for one client, not something this code infers on its own.
        client_name = getattr(self, 'client_name', None)
        if client_name:
            cfg = _registry.get_config(client_name) or {}
            amount_rules = cfg.get('check_payee_amount_rules', {})
            if amount_rules:
                for check in self.checks:
                    if check.get('payee'):
                        continue
                    amount_key = f"{abs(check['amount']):.2f}"
                    payee = amount_rules.get(amount_key)
                    if payee:
                        check['payee'] = payee
                        print(f"  ℹ check #{check.get('check_number', '?')} (${amount_key}) "
                              f"payee '{payee}' inferred from check_payee_amount_rules "
                              f"(amount match, not image-verified) — confirm it's still "
                              f"correct if this vendor/amount could have changed",
                              file=sys.stderr)

        if not _CHECK_IMAGE_LIBS_AVAILABLE:
            return

        unmapped = [c for c in self.checks if not c.get('payee')]
        if not unmapped:
            return

        try:
            pdf = fitz.open(self.pdf_path)
            # Multiple checks can share one "Check images" page (e.g. a
            # 2-column grid) — a page isn't always exactly one check. Each
            # check image is preceded by a "Check number: NNNN | Amount:
            # $X.XX" text caption directly above it, so build the mapping
            # from that instead of assuming one image per page / sequential
            # order: find every caption's check number, then pick the
            # non-logo image on the same page positioned just below it and
            # left-aligned with it (logo/header images sit above the first
            # caption and aren't below any of them).
            check_number_to_xref = {}
            for page_num in range(len(pdf)):
                page = pdf[page_num]
                if 'Check images' not in page.get_text():
                    continue
                captions = []
                for block in page.get_text('dict')['blocks']:
                    for line in block.get('lines', []):
                        for span in line['spans']:
                            m = re.match(r'Check number:\s*(\d+)', span['text'])
                            if m:
                                captions.append((m.group(1), span['bbox']))
                if not captions:
                    continue
                image_rects = []
                for xref, *_ in page.get_images():
                    for rect in page.get_image_rects(xref):
                        image_rects.append((xref, rect))
                for check_num, (cx0, _cy0, _cx1, cy1) in captions:
                    best = min(
                        (r for r in image_rects if r[1].y0 >= cy1 and abs(r[1].x0 - cx0) < 10),
                        key=lambda r: r[1].y0,
                        default=None,
                    )
                    if best:
                        check_number_to_xref[check_num] = best[0]

            pairs = [(c, check_number_to_xref[c['check_number']])
                     for c in unmapped if c.get('check_number') in check_number_to_xref]

            # Opt-in Vision extraction — calls the real Anthropic API, which
            # costs money per statement with check images, so this is off
            # by default. Set BOOKKEEPING_VISION_CHECK_PAYEES=1 to enable.
            # Falls through to the pytesseract path below on any failure or
            # unavailability (missing API key/SDK, API error, etc.) — never
            # a hard failure.
            if pairs and os.environ.get('BOOKKEEPING_VISION_CHECK_PAYEES') == '1':
                try:
                    from extractors import vision_helper
                    png_images = []
                    for _check, xref in pairs:
                        base_image = pdf.extract_image(xref)
                        img = Image.open(_io.BytesIO(base_image['image']))
                        buf = _io.BytesIO()
                        img.convert('RGB').save(buf, format='PNG')
                        png_images.append(buf.getvalue())
                    payees = vision_helper.extract_check_payees(png_images)
                    for (check, _xref), payee in zip(pairs, payees):
                        if payee:
                            check['payee'] = payee
                    pdf.close()
                    return
                except Exception as e:
                    print(f"  ⚠ Vision check-payee extraction failed, "
                          f"falling back to OCR: {e}", file=sys.stderr)
                    # fall through to the pytesseract path below

            # OCR each check image exactly once and assign it to the next
            # unmapped check in order. Previously this re-OCR'd the same
            # single image (from only the first "Check images" page,
            # further pages were never reached) once per unmapped check,
            # so every check ended up with an identical, wrong payee.
            # Requires pytesseract specifically (unlike the Vision path
            # above, which only needs fitz/PIL) — skip gracefully, leaving
            # checks unmapped, if it isn't installed.
            if OCR_AVAILABLE:
                for check, xref in pairs:
                    try:
                        base_image = pdf.extract_image(xref)
                        img = Image.open(_io.BytesIO(base_image['image']))
                        ocr_text = pytesseract.image_to_string(img)
                        check['payee'] = self._extract_payee_from_ocr(ocr_text)
                    except Exception:
                        check['payee'] = ''
            pdf.close()
        except Exception:
            pass

    def _extract_payee_from_ocr(self, ocr_text):
        lines = ocr_text.split('\n')
        for i, line in enumerate(lines):
            lu = line.upper().strip()
            # BofA bill payment checks: 'To. PAYEE NAME' format
            if re.match(r'^TO[\.\ ]', lu):
                p = re.sub(r'^TO[\.\ ]+', '', line, flags=re.IGNORECASE).strip()
                p = self._clean_ocr_payee(p)
                if p and len(p) > 2:
                    return p
            if 'PAY' in lu and 'ORDER' in lu:
                if i + 1 < len(lines):
                    p = self._clean_ocr_payee(lines[i + 1])
                    if p:
                        return p
                if 'ORDER OF' in lu:
                    parts = line.split('ORDER OF', 1)
                    if len(parts) > 1:
                        p = self._clean_ocr_payee(parts[1])
                        if p:
                            return p
        return ''

    def _clean_ocr_payee(self, text):
        # No word-count cap here — real payee names are routinely 3+ words
        # ("Franchise Tax Board", "State Farm Insurance"). A prior version
        # truncated to the first 2 words, silently corrupting any longer
        # real payee name; every test fixture at the time happened to use a
        # 2-word name, so it went uncaught. Confirmed live against a real
        # BofA checking statement.
        cleaned = re.sub(r'^[^A-Za-z]+', '', text.strip())
        cleaned = re.sub(r'[^A-Za-z\s\-\.]+$', '', cleaned)
        cleaned = re.sub(r'[^A-Za-z\s\-\.]', ' ', cleaned)
        cleaned = re.sub(r'\s+', ' ', cleaned).strip()
        if len(cleaned) >= 3 and any(c.isalpha() for c in cleaned):
            return cleaned.title()
        return ''

    def aggregate_transactions(self):
        """Separate and aggregate credits/debits with client-specific rules."""
        aggs = self.transaction_aggregations()
        online_banking_credits, other_credits = [], []
        agg_credits = {a['label']: [] for a in aggs}
        for t in self.credits:
            vu = t['vendor'].upper()
            if 'ONLINE BANKING TRANSFER' in vu:
                online_banking_credits.append(
                    {'date': t['date'], 'vendor': t['vendor'],
                     'amount': t['amount'], 'count': 1})
                continue
            rule = next((a for a in aggs if a['match'] in vu), None)
            if rule:
                agg_credits[rule['label']].append(t)
            else:
                other_credits.append(t)

        credit_totals = defaultdict(lambda: {'total': Decimal('0'), 'count': 0, 'latest_date': None})
        for t in other_credits:
            v = self.normalize_vendor(t['vendor'])
            credit_totals[v]['total'] += t['amount']
            credit_totals[v]['count'] += 1
            d = datetime.strptime(t['date'], '%m/%d/%y')
            if credit_totals[v]['latest_date'] is None or d > credit_totals[v]['latest_date']:
                credit_totals[v]['latest_date'] = d

        aggregated_credits = [
            {'date': data['latest_date'].strftime('%m/%d/%y'), 'vendor': v,
             'amount': data['total'], 'count': data['count']}
            for v, data in credit_totals.items()
        ]
        aggregated_credits.extend(online_banking_credits)

        for label, txns in agg_credits.items():
            if txns:
                aggregated_credits.append(self._rollup_line(txns, label))

        aggregated_credits.sort(key=lambda x: datetime.strptime(x['date'], '%m/%d/%y'))

        adp_debits, online_banking_debits, credit_card_payments, other_debits = [], [], [], []
        agg_debits = {a['label']: [] for a in aggs}
        for t in self.debits:
            d_upper = t['vendor'].upper()
            if 'ADP' in d_upper:
                adp_debits.append(
                    {'date': t['date'], 'vendor': t['vendor'],
                     'amount': t['amount'], 'count': 1})
            elif 'ONLINE BANKING PAYMENT' in d_upper and re.search(r'\bTO\s+CRD\b', d_upper):
                # Mirror of the transfer-to-SAV/CHK case below: BofA's own
                # online banking descriptions explicitly name a credit card
                # destination ("... TO CRD 9943") for a bill payment
                # initiated via online banking transfer rather than the
                # card network's own withdrawal descriptor. Found live: a
                # real "Online Banking payment to CRD 9943" (matching the
                # last 4 of the client's own BofA card number) fell through
                # to plain withdrawals since it doesn't match
                # _KNOWN_CC_NETWORK_PATTERNS or any client cc_keywords, so
                # it was silently missed by Mode E's CC payment tie-out.
                credit_card_payments.append(
                    {'date': t['date'], 'vendor': t['vendor'],
                     'amount': t['amount'], 'count': 1})
            elif 'ONLINE BANKING TRANSFER' in d_upper:
                # "Online banking transfer" is ambiguous — it's the same
                # description whether the money is going to pay off a credit
                # card or moving into the client's own savings/checking
                # sub-account. Only the latter names its destination
                # explicitly ("... TO SAV 0295" / "... TO CHK 1234"); route
                # those to the plain withdrawals bucket instead of merging
                # them into the CREDIT CARD PAYMENTS section below, where an
                # inter-account transfer would be misleading for QB entry
                # and would wrongly feed Mode E's CC payment tie-out.
                if re.search(r'\bTO\s+(SAV|CHK)\b', d_upper):
                    other_debits.append(t)
                else:
                    online_banking_debits.append(
                        {'date': t['date'], 'vendor': t['vendor'],
                         'amount': t['amount'], 'count': 1})
            elif (_is_known_cc_network_payment(d_upper) or
                  any(kw.upper() in d_upper for kw in
                      (_registry.get_config(self.client_name) or {}).get('cc_keywords', []))):
                credit_card_payments.append(
                    {'date': t['date'], 'vendor': t['vendor'],
                     'amount': t['amount'], 'count': 1})
            else:
                rule = next((a for a in aggs if a['match'] in d_upper), None)
                if rule:
                    agg_debits[rule['label']].append(t)
                else:
                    other_debits.append(t)

        debit_totals = defaultdict(lambda: {'total': Decimal('0'), 'count': 0, 'latest_date': None})
        for t in other_debits:
            v = self.normalize_vendor(t['vendor'])
            debit_totals[v]['total'] += t['amount']
            debit_totals[v]['count'] += 1
            d = datetime.strptime(t['date'], '%m/%d/%y')
            if debit_totals[v]['latest_date'] is None or d > debit_totals[v]['latest_date']:
                debit_totals[v]['latest_date'] = d

        aggregated_other_debits = [
            {'date': data['latest_date'].strftime('%m/%d/%y'), 'vendor': v,
             'amount': data['total'], 'count': data['count']}
            for v, data in debit_totals.items()
        ]

        all_debits = aggregated_other_debits
        all_debits.sort(key=lambda x: datetime.strptime(x['date'], '%m/%d/%y'))
        online_banking_debits.sort(key=lambda x: datetime.strptime(x['date'], '%m/%d/%y'))
        credit_card_payments.sort(key=lambda x: datetime.strptime(x['date'], '%m/%d/%y'))
        adp_debits.sort(key=lambda x: datetime.strptime(x['date'], '%m/%d/%y'))

        aggregated_special_debits = []
        for label, txns in agg_debits.items():
            if txns:
                aggregated_special_debits.append(self._rollup_line(txns, label))

        # Expose on self (not just returned locally) — reconcile_comprehensive.py's
        # "flag unrecognized CC payments" check reads parser.credit_card_payments
        # via getattr with a [] default, so a parser that never sets this
        # attribute silently never gets flagged at all (found 2026-07-07: this
        # is exactly why a real Amex payment on a BofA checking statement was
        # never auto-flagged, only caught by a human noticing it by eye).
        self.credit_card_payments = credit_card_payments

        return aggregated_credits, all_debits, credit_card_payments, adp_debits, aggregated_special_debits, online_banking_debits

    def generate_report(self, check_payee_map=None, check_date_map=None):
        self.extract_check_payees(check_payee_map, check_date_map)
        credits, debits, cc_payments, adp, special_debits, transfers = self.aggregate_transactions()

        total_credits        = sum(c['amount'] for c in credits)
        total_debits         = sum(d['amount'] for d in debits)
        total_cc             = sum(p['amount'] for p in cc_payments)
        total_adp            = sum(a['amount'] for a in adp)
        total_checks         = sum(c['amount'] for c in self.checks)
        total_special_debits = sum(p['amount'] for p in special_debits)
        total_transfers      = sum(t['amount'] for t in transfers)
        service_fees      = self.service_fees

        # Combine cc_payments and online banking transfers into one transfers list
        all_transfers = sorted(
            [{'date': p['date'], 'vendor': p['vendor'], 'amount': p['amount']} for p in cc_payments] +
            [{'date': t['date'], 'vendor': t['vendor'], 'amount': t['amount']} for t in transfers],
            key=lambda x: _safe_date_key(x['date'])
        )
        total_all_transfers = total_cc + total_transfers
        total_all_deb = abs(total_debits) + abs(total_adp) + abs(total_all_transfers) + abs(total_checks) + service_fees

        calc = (self.beginning_balance + total_credits + total_debits
                + total_adp + total_special_debits + total_all_transfers + total_checks - service_fees)
        ok = _is_balanced(calc, self.ending_balance)

        report = _report_header(self.statement_type, self.client_name,
                                statement_date=self._extract_period())

        summary_rows = [
            ('Beginning Balance',         self.beginning_balance),
            ('Deposits and Credits',       total_credits),
            ('Withdrawals and Debits',     -total_all_deb),
            ('  Checks',                   abs(total_checks) if total_checks else None, 'indent'),
            ('  Payroll',                  abs(total_adp) if total_adp else None, 'indent'),
            ('  Credit Card Payments',     abs(total_all_transfers) if total_all_transfers else None, 'indent'),
            ('  Bank Fees',                service_fees if service_fees else None, 'indent'),
            ('Ending Balance',             self.ending_balance),
        ]
        report += _summary_block(summary_rows)
        report += _balance_check(ok, calc)

        report += _deposits_section(credits, total_credits)
        if debits:
            deb_rows = sorted(debits, key=lambda x: _safe_date_key(x['date']))
            report += _individual_section(deb_rows, total_debits, 'WITHDRAWALS AND DEBITS')
        if self.checks:
            report += _checks_section(self.checks, total_checks)
        if adp:
            report += _adp_section(adp, total_adp)
        if all_transfers:
            cfg = _registry.get_config(self.client_name) or {} if self.client_name else {}
            cc_group_keywords = cfg.get('cc_payment_group_keywords', None)

            # For each CC vendor mapping, determine the last reconciled statement date
            # from reconciliation_log.csv. A payment is "pending" if its date is
            # AFTER the last reconciled statement date for that card.
            cc_reconciled_dates = {}  # account_type -> last reconciled date (datetime)
            try:
                import csv as _csv
                from pathlib import Path as _Path
                from datetime import datetime as _dt
                from log_utils import get_logs_dir as _get_logs_dir
                # reconciliation_log.csv lives in the private logs dir.
                recon_log = _get_logs_dir() / 'reconciliation_log.csv'
                if recon_log.exists():
                    with open(recon_log, newline='') as _f:
                        for row in _csv.DictReader(_f):
                            if row.get('client', '').upper() == (self.client_name or '').upper():
                                at = row.get('account_type', '').lower()
                                sd = row.get('statement_date', '').strip()
                                if sd:
                                    for fmt in ('%m/%d/%y', '%m/%d/%Y', '%Y-%m-%d'):
                                        try:
                                            d = _dt.strptime(sd, fmt).date()
                                            if at not in cc_reconciled_dates or d > cc_reconciled_dates[at]:
                                                cc_reconciled_dates[at] = d
                                            break
                                        except ValueError:
                                            continue
            except Exception:
                pass

            # Tag each transfer as pending if its date is after the last reconciled CC date
            cc_vendor_map = cfg.get('cc_vendor_account_map', {})
            # cc_vendor_account_map: {keyword: account_type}, e.g. {"CITI": "citi_costco"}
            annotated_transfers = []
            for t in all_transfers:
                vendor_upper = t['vendor'].upper()
                pending = False
                for kw, at in cc_vendor_map.items():
                    if kw.upper() in vendor_upper:
                        last_recon = cc_reconciled_dates.get(at)
                        if last_recon:
                            try:
                                from datetime import datetime as _dt2
                                for fmt in ('%m/%d/%y', '%m/%d/%Y'):
                                    try:
                                        pay_date = _dt2.strptime(t['date'], fmt).date()
                                        break
                                    except ValueError:
                                        pay_date = None
                                if pay_date and pay_date > last_recon:
                                    pending = True
                            except Exception:
                                pass
                        else:
                            pending = True  # no reconciled date at all → pending
                        break
                annotated_transfers.append({**t, 'pending': pending})

            report += _cc_payments_section(annotated_transfers, total_all_transfers,
                                           title='CREDIT CARD PAYMENTS',
                                           group_vendor_keywords=cc_group_keywords)
        service_fee_items = getattr(self, 'service_fee_items', [])
        if service_fee_items:
            fee_rows = sorted(service_fee_items, key=lambda x: _safe_date_key(x['date']))
            report += _individual_section(fee_rows, self.service_fees, 'BANK FEES')
        return report

    def _extract_period(self):
        m = re.search(r'for\s+(\w+ \d+, \d{4})\s+to\s+(\w+ \d+, \d{4})', self.text)
        if m:
            return f"{m.group(1)} - {m.group(2)}"
        return 'Unknown Period'

    def _extract_closing_date(self):
        """Statement period end date as MM/DD/YY, matching other parsers'
        self.closing_date convention (used to key recon_log.json entries)."""
        m = re.search(r'for\s+\w+ \d+, \d{4}\s+to\s+(\w+ \d+, \d{4})', self.text)
        if not m:
            return None
        try:
            return datetime.strptime(m.group(1), '%B %d, %Y').strftime('%m/%d/%y')
        except ValueError:
            return None


# ═══════════════════════════════════════════════════════════════════════════════
# SAVINGS ACCOUNT PARSERS
# ═══════════════════════════════════════════════════════════════════════════════

class BankOfAmericaSavingsParser(BankOfAmericaCheckingParser):
    """
    Bank of America Business Savings.
    Same transaction structure as BofA Checking.
    """
    statement_type = "Bank of America Business Savings"

    def generate_report(self, check_payee_map=None):
        # Savings accounts don't have checks or CC payments sections
        self.extract_check_payees(check_payee_map)
        credits, debits, _, _, _, online_banking = self.aggregate_transactions()

        # Online banking transfers (e.g. transfers to checking) are debits
        # on savings accounts — include them in the withdrawals section
        all_debits = debits + [
            {**t, 'amount': abs(t['amount'])}
            for t in online_banking
            if t.get('amount', 0) < 0
        ]

        total_credits = sum(c['amount'] for c in credits)
        total_debits  = sum(d['amount'] for d in all_debits)

        report = _report_header(self.statement_type, self.client_name,
                                statement_date=self._extract_period())
        report += _summary_block([
            ('Beginning Balance',      self.beginning_balance),
            ('Deposits and Credits',   total_credits),
            ('Withdrawals and Debits', total_debits),
            ('Ending Balance',         self.ending_balance),
        ])

        calc = self.beginning_balance + total_credits - total_debits
        ok = _is_balanced(calc, self.ending_balance)
        report += _balance_check(ok, calc)

        if not ok:
            raise ValueError(
                f"BankOfAmericaSavingsParser balance check FAILED: "
                f"computed {calc} != statement {self.ending_balance} "
                f"(diff {abs(calc - self.ending_balance)}). "
                f"Credits={total_credits}, Debits={total_debits}. "
                f"Check for missing transactions."
            )

        report += _deposits_section(credits, total_credits)
        report += _charges_section(all_debits, total_debits, title='WITHDRAWALS AND DEBITS')
        return report


from parsers.registry import register  # noqa: E402
register("bofa_credit", "Bank of America Business Credit Card",
         BankOfAmericaCreditCardParser, is_credit_card=True)
register("bofa_checking", "Bank of America Business Checking", BankOfAmericaCheckingParser)
register("bofa_savings", "Bank of America Business Savings", BankOfAmericaSavingsParser)

