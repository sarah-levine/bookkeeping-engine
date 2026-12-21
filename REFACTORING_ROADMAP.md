# Refactoring Roadmap

Items here are known issues with root causes identified but not yet fixed.
Per CLAUDE.md policy: every patch-only fix must land here before being shipped.
Fix in Claude Code where noted — these require proper branching and testing.


### Historical `payroll_log.csv` `bank_credit` values may be overstated for pre-2026-11-09 runs with a non-cash reclass line — needs re-deriving from source PDFs, not a code fix (found 2026-11-08, root cause FIXED for all formats, historical backfill still open)

`append_payroll_log()`'s `bank_credit` field used to equal the payroll
journal's full Credit total (`check_balance()`'s `total_c`), which silently
includes non-cash reclass lines that never touch the bank — an S-corp 2%
shareholder medical premium (`adp_payroll_tipped`, `adp_payroll_details`) or
a pre-tax health insurance deduction (`adp_payroll_departments`). Those
lines balance the journal but aren't real ADP bank debits, so `bank_credit`
overstated the true cash-out by exactly that non-cash amount whenever one
of those lines was present — silently corrupting Mode C's payroll↔checking
tie-out for every affected run (it would report "DOES NOT TIE" or a false
variance against the real bank statement, which always reflects the true
cash-out).

Caught live reconciling a real Paintbox Hair Studio 10/30/2026 payroll run:
S-corp 2% medical premium $948.13 inflated `bank_credit` from the true
$6,855.88 cash-out (matching both the ADP Payroll Liability PDF's "Total
Cash Required" and the checking statement's actual ADP debits) to
$7,830.93 (the full journal total).

**Root cause fixed** this session: added `bank_cash_out()` in
`payroll_clients/base.py`, which sums only rows posted to the configured
`bank_account` (or `payroll_bank_account` for Square), and wired it into
`append_payroll_log()` via a new optional `bank_account` kwarg, passed from
all format runners that have a bank-account concept
(`adp_payroll_tipped`, `adp_payroll_details`, `adp_payroll_departments`,
`adp_payroll_professional`, `adp_payroll_1099`, `square_payroll`).
`adp_labor_distribution` (`duran_hcp`) initially had no `bank_account`
config field (its journal structure differs), so it was left on the old
total-credit fallback — **also fixed later the same session** once a real
Duran HCP checking-statement tie-out exposed the identical pattern in its
Admin (Div 10) journal: 401k Withholding + VSP credit lines sit alongside
the real `"210 Payroll Clearing"` bank entries. Each division's config
already carries a `clearing_account` field that serves the same purpose
as `bank_account`, so it's now passed the same way. Regression coverage:
`tests/test_bank_cash_out.py`.

**Still open — historical backfill**: the already-logged `payroll_log.csv`
rows for clients on the affected formats (`de_anza` — adp_payroll_departments,
`jojo_hair_studio` — adp_payroll_details, `paintbox_hair_studio` —
adp_payroll_tipped, `duran_hcp` — adp_labor_distribution, Admin division
only) predating each format's fix date may have an inflated `bank_credit`
whenever that run had a nonzero non-cash reclass line — there's no way to
tell which specific historical rows were affected without re-parsing each
run's original source PDFs (not available in this session; would need to
be pulled from the archived Payroll PDFs in Google Drive under
`Bookkeeping/<Client>/Payroll/`, keeping in mind only the 2 most recent are
retained per client). Entries this session could correct with data
actually in hand have been fixed directly in `payroll_log.csv`:
- Paintbox `10/30/2026` ($7,830.93 → $6,855.88)
- Duran HCP Admin `07/10/2026` and `07/24/2026` ($4,140.30 → $3,662.18 each)

Still unconfirmed and NOT backfilled (no source PDF re-parsed this
session) — treat any Mode C tie-out against these as suspect until
re-derived:
- Duran HCP Admin: `05/01/2026` ($4,140.30), `05/15/2026` ($4,140.31),
  `05/29/2026` ($4,140.38), `06/12/2026` ($4,140.30), `06/26/2026`
  ($4,140.30) — all suspiciously identical to the two confirmed-wrong
  07/2026 values, strongly suggesting the same $478.12 (401k + VSP)
  overstatement, but not verified against source PDFs.
- Any pre-2026-11-08 de_anza / jojo_hair_studio / paintbox_hair_studio
  entries not listed above as already fixed.


### `adp_payroll_professional`'s `bank_credit` lumped manual-check net pay into the same ADP-cash-out total as direct deposits (found and FIXED 2026-12-05)

A Payroll Details PDF marks each employee's pay line either
`DirectDeposit/Checking/AccountNo:...` or `ManualCheck/CheckNo:NNNN`.
`parse_company_totals()`'s `net_pay` figure summed both kinds together,
and `_build_journal()` credited the whole thing to the bank account as one
`"NET PAY"` row — so `bank_cash_out()` (the same function behind the
historical `bank_credit` fix above) counted the manual check as part of
this run's ADP-driven cash-out. A manual check doesn't clear that way: it's
a numbered paper check that clears on its own schedule, so the checking
statement's ADP WAGE PAY debit on the check date never includes it. This
silently overstated `bank_credit`, which would have broken Mode C's tie-out
the moment that statement was reconciled — the exact same failure mode as
the non-cash-reclass-line bug above, just a different root cause specific
to this one format.

**Found via**: reconciling a real MP Cheng DDS Inc payroll run (check date
11/6/26). One employee (manual check #4578) was paid $470.64 by paper
check instead of direct deposit; logged `bank_credit` came out to
$25,463.58 instead of the true $24,992.94 (which matches the Payroll
Liability PDF's own "Total Cash Required" figure exactly).

**Root cause fixed** this session: new `parse_manual_checks()` in
`payroll_clients/adp_payroll_professional.py` extracts each manual check's
employee/check-number/amount; `_build_journal()` now credits direct-deposit
net pay and each manual check to the bank account as separate rows (same
account — the cash does leave the same bank, just later and via a
different instrument — only the memo differs), and `bank_cash_out()`
excludes any row memo'd `"Manual Check"` from its ADP-cash-out sum.
Regression coverage: `tests/test_adp_payroll_professional_manual_check.py`.

**Historical backfill**: `adp_payroll_professional` is only used by
`mp_cheng`. Checked every Payroll Details PDF still in hand this session
(10/23/26, 11/6/26, 11/20/26, 12/4/26) for `ManualCheck` markers: 11/6/26
has one ($470.64, #4578); 11/20/26 has two ($619.14 #4587, $582.72 #4584);
10/23/26 and 12/4/26 have none. 10/23/26's already-merged
`payroll_log.csv` entry is confirmed unaffected; 11/20/26 will get the
fixed treatment when that run is processed. Pre-10/23/26 `mp_cheng`
entries (6/5/2026 through 8/28/2026) could not be checked — source PDFs
no longer available this session — so a manual check affecting one of
those is possible but unconfirmed; treat any Mode C tie-out against them
as suspect until re-derived from the archived PDFs in Google Drive.


### `CitiVisaCostcoParser` dropped three real charges on a real statement: one credit-keyword misclassification (FIXED) and two OCR-garbling shapes (FIXED), one unresolved amount corruption (OPEN — needs manual entry) (found and mostly fixed 2026-12-07)

Reconciling a real JoJo Hair Studio Citi Costco Anywhere Visa statement
(closing 10/20/26) that had been sitting unreconciled for two cycles
surfaced three independent extraction bugs, all caught by the balance
check correctly refusing to let a short statement through:

1. **FIXED** — `_classify_cc_transaction()`'s bare `'CREDIT' in v`
   substring check misclassified a real $270.02 purchase as a statement
   credit, because the third-party bill-pay processor's own business name
   happens to contain "Credit Card" (pdftotext concatenated it with no
   spaces, e.g. a fused token like `CONTOSOBILLPAYCREDITCARDSVC`). This
   also inflated the parser's own "amount missing from this cardholder
   section" residual by the same $270.02, since that residual is computed
   against amounts actually landed in `self.charges`, and the
   misclassified row never got there. Fixed by requiring `\bCREDIT\b` (a
   real word, not fused into a longer token) — `tests/
   test_classify_cc_transaction.py`.
2. **FIXED** — a transaction date letter-spaced on only the month side of
   the slash (`'1 0 / 11'`, day already printed as one joined token
   `'11'`) broke `DATE_PAT`'s `\d{2}/\d{2}` match entirely, silently
   dropping a real $147.00 charge — not a formatting glitch, the line
   never became a row at all.
3. **FIXED** — a dollar amount where only the decimal point and cents
   digits were letter-spaced (`'$ 11 . 0 2'`) broke `p_amt`'s requirement
   of a literal `$` immediately before digits, silently dropping a real
   $11.02 charge the same way.
   Regression coverage for #2 and #3: `tests/
   test_citi_visa_costco_synthetic.py`'s `CitiVisaCostcoPartiallySpacedDateAndAmountTest`.
4. **OPEN — needs manual entry, not a code fix**: one remaining $100.00
   charge (a vendor name on this real statement OCR'd as e.g. `sioo.oo`
   instead of `$100.00` — letter-substituted digits with no literal `$`
   at all) is deliberately left unparsed. Generalizing a fix for this
   shape risks false-matching ordinary text elsewhere (there's no
   structural anchor like a date's slash to constrain it), so it's safer
   to let the existing "MISSING — enter manually" placeholder do its job
   and have a human supply the amount from the PDF than to guess at a
   brittle letter-substitution regex. After fixes #1-3, this is the
   *only* remaining gap on the real statement (confirmed: the balance
   check's diff dropped from $258.02 to exactly $100.00).


### `_classify_cc_transaction()` missed a checking-to-card payment transfer with no "PAYMENT"/"PYMT"/"AUTOPAY" keyword (found and FIXED 2026-12-07 — went through two wrong turns first)

A real JoJo Hair Studio Bank of America Business Credit Card statement had
an `ONLINE/MOBILE RECURRING FROM CHK 1542` line — a transfer in from the
linked checking account to pay down the card, bundled by BofA's own
statement under "TOTAL PAYMENTS AND OTHER CREDITS" alongside its sibling
`PAYMENT FROM CHK` lines (which already classified correctly because they
contain the literal word "PAYMENT"). This one has no "PAYMENT"/"PYMT"/
"AUTOPAY" substring at all, so it fell through to the generic "negative
amount → credit" fallback, mislabeling a balance payment as a merchant
credit/return.

**This fix went through two wrong turns before landing** — worth
recording in full since both were caught by checking against real data
rather than reasoning alone:
1. First version: added "FROM CHK" as a payment keyword. Correct
   conclusion, but accidentally untestable against the real statement at
   first — `'FROM CHK' in v_compact` can never match, since `v_compact`
   strips all whitespace while the literal keyword string still has a
   space in it; the real statement's "FROM" was additionally OCR-letter-
   spaced into "F ROM", which the literal (non-compacted) `v` check also
   couldn't match. Caught immediately by re-running against the real
   fixture instead of trusting the diff.
2. Second version: after the user pushed back ("FROM chk is a credit"),
   reverted to classifying it as a credit and reformatted the displayed
   description to "Check #1542", reasoning that "CHK" meant a check
   number. This was wrong in the other direction — cross-referencing the
   *paired checking statement's* own text for this exact transaction
   ("Online Scheduled Payment to ACCT# 9943 Confirmation# 2197185257")
   proved it conclusively: 9943 is this same credit card's own account
   number, and the confirmation number matches the tail of the credit
   card statement's own 20+ digit reference number for the same line.
   There is no check anywhere in this transaction — "1542" is the linked
   checking account's number, not a check number. Presented back to the
   user with that evidence, who confirmed it's a payment after all.

**Root cause fixed** (final): "FROM CHK" keyword added to the same
amount<0-gated check as PYMT/AUTOPAY, checked against `v_compact` with
the keyword *itself* space-stripped too (`'FROMCHK' in v_compact`, not
`'FROM CHK' in v_compact`) so it also matches the real statement's
OCR-letter-spaced "F ROM CHK" shape. Regression coverage:
`ClassifyCcTransactionFromChkKeywordTest` in
`tests/test_classify_cc_transaction.py` and
`test_bare_from_chk_classifies_as_payment` in
`tests/test_bofa_credit_synthetic.py`.

**Not backfilled**: the real JoJo statement's `$424.43` line was entered
into QuickBooks as a credit (per the second, now-known-wrong version of
this fix) before the final correction landed — that one entry may need
manual recategorizing in QuickBooks if it hasn't been already; this
roadmap only tracks the engine-side fix, not what's already been keyed
into QB from an earlier turn.


### `qa_reconciliation.py` doesn't scope a combined checking+savings PDF's two accounts apart (found 2026-10-25, not fixed)

`run_reconciliation()` runs the whole PDF through `reconcile_comprehensive.py`
in one subprocess call for a combined-statement account (Citi checking+
savings in one PDF is the same `pdf_path` tagged with both statement types
-- see the Step-0/PR #63 history above). For a combined account, that one
subprocess emits BOTH reports' text back-to-back in one stdout blob, and
`parse_recon_output()` has no concept of "which report this chunk belongs
to" -- it just scans the entire concatenated text for section markers, so
a QA run meant to check only the checking side also picks up the savings
side's CREDITS/DEPOSITS and WITHDRAWALS AND DEBITS sections and merges them
into the same comparison.

Found live: QA'ing MP Cheng DDS Inc's Citi checking statement against
QuickBooks, the "DEPOSITS AND OTHER CREDITS" table included the savings
account's $5.21 INTEREST credit, and "CHECKS AND PAYMENTS" included its
$5.97 SERVICE CHARGE debit -- neither belongs to the checking account being
compared. Didn't affect that day's actual finding (a $275 QB data-entry
error on Kifer Commercial Park HOA, confirmed independently via the
beginning/ending balance math), but it will silently corrupt a QA
comparison on any statement where the savings-side noise coincides with a
real checking-side issue, or just adds persistent false "missing" rows to
every combined-account QA run. Needs `parse_recon_output()` (or
`run_reconciliation()`) to split on the per-report header line (e.g.
"CITI BUSINESS CHECKING" vs "CITI BUSINESS SAVINGS") and scope extraction
to only the report matching the statement type being QA'd -- not fixed
this session, since it touches the same shared text-parsing function two
other fixes landed in today (PRs #67, #72) and deserves its own focused
pass rather than a third change stacked in the same spot.


### BofA checking/savings check-payee OCR silently fails on cursive handwriting (found 2026-10-25, not fixed)

`BankOfAmericaCheckingParser.extract_check_payees()`'s default path OCRs
each check image with pytesseract and feeds the result to
`_extract_payee_from_ocr()`, which looks for a `"To. PAYEE NAME"` (or
similar) line. Confirmed live on two separate real checks this session
(Paintbox Hair Studio LLC, then JoJo Hair Studio Inc check #1095): when the
"Pay to the order of" line is handwritten in cursive, tesseract's raw
output is pure noise (`'Senor, 24 ken'`, `'rye aL L7 SF SASMA TSE'` for
check #1095) with no recognizable payee line at all — `_extract_payee_from_
OCR()` then has nothing to match against, so `check['payee']` silently
stays blank with no warning printed anywhere in the report.

This isn't a regex/line-wrap bug in `_extract_payee_from_ocr()` (a
narrower version of this was diagnosed earlier the same session for
Paintbox and assumed to be the whole story) — pulling the actual check
image and viewing it directly confirmed the image itself is legible to a
human/multimodal reader (check #1095's payee was "JMJ Signature", confirmed
against the client's own QuickBooks register) but tesseract's OCR output
on handwritten cursive is fundamentally unusable, regardless of how
`_extract_payee_from_ocr()`'s parsing is tuned.

The engine already has a working alternative: `BOOKKEEPING_VISION_CHECK_
PAYEES=1` routes through `extractors/vision_helper.py`'s Claude Vision
call instead of pytesseract, which should handle cursive far better — but
it's opt-in (real API cost per statement with check images) and was never
actually exercised this session; its success rate on handwritten checks is
unverified. Not fixed this session — needs either (a) turning Vision on by
default for checks specifically (not full-statement Vision fallback) once
its cost/accuracy tradeoff is evaluated against a batch of real cursive
checks, or (b) at minimum, printing a loud "payee not extracted — OCR
produced no usable text" warning instead of silently leaving the payee
blank, so this doesn't require a human to notice and ask every time.


### `sync_tracker.yml`'s 2-hourly `backfill_tracker()` writes the live Google Sheet from `reconciliation_log.csv` with no status check at all (found 2026-10-25, not fixed)

`sheets_updater.backfill_tracker()` → `send_morning_digest.get_tracker_date()`
→ `load_reconciliation_log()` picks the most recent `statement_date` per
(client, account_type) across every row in `reconciliation_log.csv` —
it never looks at `recon_log.json`'s `status` field at all. Meanwhile
`log_utils.write_both_logs()` writes `reconciliation_log.csv` on every
non-ERROR run, DONE or IN_PROGRESS alike (that's how `reconcile_comprehensive.py`
--no-prompt/"later" previews are visible to the digest). So any IN_PROGRESS
preview, for ANY account type (not just payroll), sits in
`reconciliation_log.csv` ready for the next cron tick (every 2 hours) to
push straight into the live, client-visible Sheet — even though the
in-chat "sheet update deferred" message implies it won't.

Caught live 2026-10-25: a non-interactive JoJo Hair Studio payroll run
(before the `append_payroll_log`/`append_digest_log` confirm-gate fix in
PR #65) wrote `10/15/26` directly via `update_sheet()`, independent of this
cron path — but the cron path is a second, still-open route to the exact
same outcome for every account type the fixed-cell tracker covers, not just
payroll. `payroll_log.csv`/`reconciliation_log.csv` don't carry a
done/in-progress flag the cron could check, so the real fix needs either:
(a) a status column added to `reconciliation_log.csv` that `backfill_tracker()`
filters on, or (b) having `backfill_tracker()` cross-reference
`recon_log.json`'s `status` per (client, account_type, statement_date)
before writing a cell. Not fixed this session — scoping it properly (CSV
schema change touches every writer: `write_both_logs()`, `mark_clean.py`,
`append_payroll_log()`, `sync_log_from_sheet()`) is a bigger change than
the immediate payroll regression it was found alongside.


### No supported way to record a QB confirmation in a non-interactive session — `_qb_confirm()` and `manual_statement_entry.py`'s `input()` both hard-require a real TTY (found 2026-09-07, patched not fixed)

`payroll_clients/base.py::_qb_confirm()` auto-answers "later" whenever
`os.environ.get('BOOKKEEPING_NO_PROMPT')` is set **or** `not
sys.stdin.isatty()` — the isatty check fires unconditionally in this chat
environment, which has no real terminal attached to stdin. Piping `"done"`
into stdin (`echo "done" | python3 payroll.py ...`) does not help: the
isatty check short-circuits before anything reads the pipe.
`manual_statement_entry.py`'s `run()` has the same shape via a plain
`input()` call with no non-interactive path at all.

**Found via**: Paintbox Hair Studio payroll run 08/14/2026 — after the user
confirmed "done" in chat, `echo "done" | python3 payroll.py ...` still
logged `IN_PROGRESS` ("[--no-prompt] Auto-answered: later"), because
`_qb_confirm()` never got far enough to read the pipe.

**Patched, not fixed**: worked around live by monkeypatching the
already-imported name with `unittest.mock.patch.object(...)` per run —
`payroll_clients.<format_module>._qb_confirm` for payroll (patching
`payroll_clients.base._qb_confirm` alone doesn't work: each format module
imports the name directly, e.g. `from payroll_clients.base import
_qb_confirm` in `adp_payroll_tipped.py`, so the submodule's own bound
reference has to be patched instead), and `builtins.input` for
`manual_statement_entry.py`. This works but has to be rediscovered/rebuilt
by hand for every script and every run — nothing prevents a future call
site from reproducing the same "stuck on later" surprise, and there's no
single supported entry point an agent or script can call to say "a human
already confirmed this, log it as DONE."

**Root cause fix**: give both scripts a real non-interactive confirmation
path — e.g. a `--confirmed-done` flag (distinct from `--no-prompt`'s
"assume later") that sets status to DONE without touching the isatty/input
logic, or a shared `qb_confirm(label, *, non_interactive_result=None)`
helper both scripts call so the override lives in one place instead of two
divergent ad-hoc mechanisms (isatty-gated function vs. bare `input()`).
Not fixed here — changes the confirmation contract for every payroll
format and the manual-entry path, so it deserves its own review rather
than a rushed change alongside an unrelated payroll run.


### `manual_statement_entry.py` hand-builds parser instances via `__new__`, bypassing `__init__` — breaks every time a parser gains a new instance attribute (found 2026-08-25, patched not fixed)

`manual_statement_entry.py`'s `run()` never constructs a parser through its
normal `__init__` (which takes `pdf_path=None`, `client_name=None` and sets
up all instance state). Instead it does `parser_cls.__new__(parser_cls)` and
then hand-sets ~20 attributes explicitly, one line per attribute, because
some parser `__init__` methods do PDF-only work (`self.text =
self._extract_text()`) that would crash with no `pdf_path`. This means the
hand-rolled attribute list is a second, separately-maintained copy of "every
attribute a manual-entry-supporting parser's `__init__` sets" — nothing
enforces the two stay in sync.

**Found via**: adding a `cardholder` attribute to `BMOCreditCardParser` (see
`parsers/bmo.py`, PR #54) broke `manual_statement_entry.py` immediately —
`AttributeError: 'BMOCreditCardParser' object has no attribute 'cardholder'`
at `load_from_dict()`, since the hand-rolled attribute list didn't know
about it. Patched by adding `parser.cardholder = None` to that list in the
same PR — a real ship-blocking bug (not a null case) but a patch, not a fix:
the next new attribute on *any* manual-entry-supporting parser
(`BMOCreditCardParser`, `CitiVisaCostcoParser`, etc.) will silently
reproduce this exact crash, and nothing will catch it until a real manual
entry run breaks.

**Root cause fix**: give parsers a manual-entry-safe construction path that
doesn't require a second hand-maintained attribute list — e.g. a
`classmethod` per parser (`from_manual_data(data)`) that each parser class
owns and keeps in sync with its own `__init__`/`load_from_dict`, or split
`__init__` so the PDF-only work is opt-in (`if pdf_path: self._extract_and_parse()`)
and the no-PDF path can safely run the full constructor. Not fixed here —
touches every manual-entry-registered parser class, not just BMO, and
deserves its own test pass across all of them rather than a rushed change
alongside an unrelated feature.


### `_charges_section()`'s paired-vendor DR/CR rendering silently fabricates a value on an odd transaction count (found 2026-08-13, not fixed)

`parsers/report.py::_charges_section()` supports a `paired_vendors` config
(vendor name → debit/credit account pair) for vendors whose transactions
should render as a DR/CR journal split instead of a flat line — e.g. a
401k vendor debiting a match-expense account and crediting a withholding
liability. The pairing loop (`for i in range(0, len(amounts), 2)`) assumes
transactions always arrive in even-numbered pairs. When a real statement
has an odd count for that vendor+date, the leftover transaction has no
partner: the code prints a warning and reuses that transaction's own
amount as its fabricated "CR" side, rather than giving it its own
single-line entry.

**Found via**: a real client's checking statement had 3 (not the assumed
even number) same-day, same-amount Empower withdrawals. Since all three
were identically $577.11, reusing the amount for the odd one's synthetic
CR side happened to produce the numerically correct output — but this is
a coincidence of the specific data, not a property of the code. If the
odd-one-out's amount had differed from the others (a very plausible real
scenario — e.g. a new employee's first, smaller contribution alongside
two existing ones), the fabricated CR value would be wrong, and nothing
in the code or its warning message would indicate a wrong dollar amount
was booked — only that the count was odd.

**Root cause fix**: when the count is odd, don't fabricate a CR partner —
render the leftover transaction as its own plain single-line entry (same
as an unpaired vendor), or explicitly flag it as needing manual review
before it's included in a journal entry, rather than silently completing
a phantom pair. Not fixed here — this session's real occurrence happened
to be numerically harmless (confirmed by hand against the source PDF
before committing), and the fix deserves its own verification pass rather
than a rushed inline patch.


### Mode E's "unrecognized CC payment" check is session-scoped, not log-scoped — flags real, already-reconciled payments as false positives (found 2026-08-11, not fixed)

`reconcile_comprehensive.py`'s checking-statement flow (~line 1434-1472)
flags a CC payment debit as `"Unrecognized ... payment ... — no ... statement
on file (ASK CLIENT) — Not Recognized Account"` whenever the matching card
issuer (Amex, or Chase via `chase_ink`/`chase_united`/`chase_sapphire`)
wasn't *also reconciled in this same process invocation*
(`_session_stmt_types`, populated only from statements processed in this
run). It writes each flag as an open manual issue to `recon_log.json`.

This contradicts this file's own README, which describes the checking
auto-sequence's CC tie-out (Mode E) as checking "against already-logged
data — no new PDFs needed." The actual code never reads
`reconciliation_log.csv`/`recon_log.json` for this check at all — only
in-memory session state. Any time a checking statement is reconciled as a
separate command/session from its paired credit-card statement (the normal
case — CC and checking statements typically arrive and get reconciled on
different days), every real, already-reconciled CC payment gets
mis-flagged as unrecognized.

**Found via**: reconciling MP Cheng's CitiBusiness Checking statement
(07/31/26) in a separate process from the Chase Sapphire statement
(08/06/26) reconciled minutes earlier the same session. Two payments
($1,115.57 on 07/06/26, $7,913.87 on 07/17/26) were flagged
"unrecognized," but both already have matching, already-reconciled Chase
statements in `reconciliation_log.csv` (`chase_sapphire` and `chase_ink`
respectively, `source=mark_clean`). Manually removed both spurious manual-
issue entries from `recon_log.json` before committing (see
`Bookkeeping-clients` commit `7f91789`); the checking statement's own
DONE/IN_PROGRESS log entry is separate and unaffected by this bug.

**Root cause fix**: replace the `_session_stmt_types` membership check with
a real lookup against `reconciliation_log.csv`/`recon_log.json` for the
client — does an already-logged statement of the relevant card type
(`chase_ink`/`chase_united`/`chase_sapphire`/`amex`) exist covering a
period that could plausibly include this payment date? Exact matching
semantics (amount-based? date-window-based? just issuer-type presence,
matching the current coarse check?) need real design thought, not a rushed
patch — that's why this is logged here rather than fixed inline.

**Symptom mitigated, root cause still open (2026-11-12):** every occurrence
used to write its own `append_manual_issue()` entry keyed on the full
sentence (identical except for amount/date), so a single recurring false
positive piled up one near-duplicate entry per run — one client had
accumulated 7+ separate "Unrecognized Amex payment ..." entries this way.
`log_utils.append_cc_payment_issue()` now consolidates all occurrences for
a given (client, card) into one manual issue holding a growing `items`
list, rendered as a bulleted list in the `issue` text instead of a wall of
duplicate sentences. This only de-duplicates the digest/log noise — the
underlying session-scoped detection above is unchanged and still needs the
real fix described above.

**Two more prerequisite bugs found (2026-08-24), compounding the above for
`amex_checking` specifically:**

1. `parsers/amex.py`'s `amex_checking` report-generation path (~line 730-778)
   classifies checking debits into a local `cc_payments` list correctly
   (using the shared `_is_known_cc_network_payment()` plus `cfg['cc_keywords']`
   — `'AMEX EPAYMENT'` is already in the known-network pattern list), but
   then does `withdrawals.extend(cc_payments)` and never assigns the list to
   `self.credit_card_payments`. Every other checking parser (`bofa.py`,
   `usbank.py`, `wells_fargo.py`, `citi.py`, `northern_trust.py`) sets
   `self.credit_card_payments` explicitly; `amex.py`'s checking path does
   not. `reconcile_comprehensive.py`'s flag check reads
   `getattr(parser, 'credit_card_payments', [])` — for every `amex_checking`
   statement this is always `[]`, so the flag check above never runs at all
   for this account type, independent of the session-scoping bug.
2. Even with #1 fixed, the flag check's issuer detection
   (`'AMERICAN EXPRESS' in vendor`) only matches the literal phrase
   "AMERICAN EXPRESS" — real Amex-issued checking statements describe the
   debit as `"Amex Epayment Ach Pmt"`, which does not contain that phrase.
   The check needs to also match `'AMEX'`.

**Found via**: user asked "isnt there a checking account?" for FCBA
Academy, surfacing two unreconciled `amex_checking` statements (06/30/26,
07/31/26). The 06/30/26 statement's "Amex Epayment Ach Pmt" debit (with a masked
trailing-digits reference) for $13,113.67 doesn't match either payment line on the already-
reconciled Amex statement covering that period ($27,090.32 on 7/13,
$20,000.00 on 7/28) — a real, currently-undetected tie-out gap. Manually
verified by grepping the raw Amex PDF and flagged as an open manual issue
in `recon_log.json` (see `Bookkeeping-clients` commit `a571998`) since no
automated check caught it. The July statement's two Amex payments
($27,090.32 on 7/14, $20,000.00 on 7/29) do tie out cleanly to the same
Amex statement — confirmed by hand, not by any existing check.

**Requested**: Sarah asked for the check to be built out properly —
amount-level cross-referencing (does this checking-side CC payment amount
match a specific already-logged CC-side payment/period, not just "was any
statement of this issuer type reconciled ever/this-session") so cases like
the $13,113.67 gap above are flagged automatically instead of requiring a
manual grep. Combine with the root-cause fix above and the two prerequisite
bugs when this gets picked up.


### `reconcile_comprehensive.py`'s Step-0 log sync assumes `main` is the only source of truth — clobbers unmerged feature-branch log writes (found 2026-08-11, not fixed)

`_sync_logs_before_write()` (`reconcile_comprehensive.py`) pulls
`recon_log.json` / `reconciliation_log.csv` / `payroll_log.csv` from
`Bookkeeping-clients` via the GitHub REST API (`tools.github_clients.sync_down()`)
before every real write, specifically to stop a stale local clone from
silently clobbering another session's already-committed work. That's the
right fix for the workflow it was built for (single session working
directly against `main`).

It's the wrong fix in a branch-based PR workflow: `sync_down()` reads from
`main`, with no notion of "what branch is `BOOKKEEPING_CLIENTS_DIR`
actually on." A session doing legitimate work on an unmerged feature
branch (e.g. `claude/reconcile-4t22w9`, committed and pushed but not yet
merged to `main`) will have that work silently overwritten in its own
working tree the next time it runs a real (non-`--dry-run`) reconciliation
— the exact failure mode the sync was built to prevent, just pointed at
the wrong ref for this workflow.

**Caught live**: two just-committed MP Cheng payroll `DONE` log rows
(pushed to the feature branch, not yet merged) were wiped from the local
`payroll_log.csv` working tree mid-session by this sync, immediately
before a Chase Sapphire credit-card reconciliation write. Caught by
`git status`/`git diff` before committing, not by the tool itself — nothing
in `_sync_logs_before_write()`'s output flags that it just discarded
uncommitted-to-main work. Recovered via `git checkout --` (the git history
was untouched, only the working tree was overwritten) and re-applied the
Chase entry directly through `log_utils.write_both_logs()`, bypassing the
sync for that one run.

**Not fixed here** — needs a real design decision, not a quick patch:
either make `sync_down()` branch-aware (pull the branch
`BOOKKEEPING_CLIENTS_DIR` is actually checked out on, not hardcoded
`main`), or detect/skip the sync entirely when the local clone is on a
non-`main` branch with unpushed-to-main commits ahead of `main`, or accept
that this workflow requires merging feature branches promptly and treat a
long-lived unmerged branch as the actual bug. Whichever direction, it's a
policy choice for how this repo's branch-based sessions are meant to work,
not something to decide unilaterally mid-reconciliation-run.

**Struck again, 2026-12-20 — this time not caught before commit, real
(though recoverable) data loss**: Needles Studio's Wells Fargo Signify
Credit Card 07/15/26 `IN_PROGRESS` entry was committed and pushed to the
feature branch but left unmerged (the user said "later," so per the
existing session practice at the time only `DONE` entries got merged to
`main` right away). Multiple other clients' reconciliation/payroll runs
over the following two weeks of session time each ran this same
`main`-only sync, and one of them silently dropped the Needles entry from
the local working tree — unlike the MP Cheng incident above, this one
wasn't spotted via `git status`/`git diff` before the next commit, so the
entry was genuinely absent from every commit from that point on,
including ones already merged to `main`. Recovered by re-running the
source statement to regenerate an equivalent entry — no real financial
data was lost since the user hadn't entered it into QuickBooks yet, but
the tracker's record of it was gone for about two weeks of session time
before anyone noticed.

**Mitigation adopted this session (still not a root-cause fix)**: every
`IN_PROGRESS` write now gets committed, pushed, PR'd, and merged to
`main` immediately — the same treatment `DONE` writes already got — so no
log entry ever sits unmerged long enough for another client's sync to
clobber it. This closes the practical exposure but doesn't fix
`_sync_logs_before_write()` itself; it still silently overwrites whatever
it finds without flagging that it's discarding something, which matters
the moment this session (or another one) goes back to committing only on
`DONE`.


### `bofa.py`'s `'Payments and Other Credits' in stripped` section marker (same bug class as the label-gate sweep below, found while fixing it, not fixed)

`BankOfAmericaCreditCardParser._extract_rows()` (`parsers/bofa.py`, inside
the transaction-extraction loop, not the metadata loop the rest of this bug
class lived in) gates entry into the payments/credits section on
`'Payments and Other Credits' in stripped` — a literal-space multi-word
label, same shape as every site fixed below. Found while auditing `bofa.py`
for the label-gate sweep (2026-08-04) but deliberately left unfixed: it's
in a different method than every other site fixed in that pass (extraction
loop vs. metadata loop), so fixing it would have meant re-verifying the
whole transaction-extraction path against real fixtures rather than just
the balance/date lines already covered by `tests/dump_report.py`'s
byte-identical check — reasonable scope for its own pass, not a rider on
the metadata-only sweep.

**Root cause fix:** wrap in `contains_label()` (`parsers/base.py`, added by
the sweep below): `if contains_label(stripped, 'Payments and Other
Credits'):`. Verify against both real `bofa_credit` fixtures via
`tests/dump_report.py` before merging, same as every other change to this
file.

---

### BMO checking parser never sets `closing_date`/`statement_date` (fixed 2026-08-25, verified against real statement text only — not a real PDF fixture)
`BMOCheckingParser` never assigned `self.closing_date` or `self.statement_date`
during `parse()`, same failure mode as the BofA/Wells Fargo/Northern Trust bug
fixed 2026-07-02. Any real reconciliation run through this parser silently
logged a blank statement date.

`BMOCreditCardParser`'s half of this was fixed 2026-07-22 (`closing_date` now
parsed from the "Statement Close Date <Month> <Day>, <Year>" line, verified
against four real client fixtures once `test_parsers.py`'s date-assertion
check — added after this entry was written — surfaced it as a live failure,
exactly as predicted below).

**Fixed 2026-08-25:** `parse()` now extracts the closing date from the
statement's own "<Month> <Day>, <Year> through <Month> <Day>, <Year>" period
line (the date after "through"), same pattern as `BMOCreditCardParser`.
`load_from_dict()` also now accepts `closing_date`/`statement_period` keys
for manual-entry statements. Confirmed the wording against a real client's
photographed BMO Premium Business Checking statement (11 pages, De Anza
Appliance, 07/2026) — genuine real statement text, not a guess — but this is
**not** the same as real-fixture verification: a photo isn't machine-readable
text, so the exact whitespace/column behavior `pdftotext -layout` would
actually produce is still unconfirmed. `tests/test_bmo_checking.py` covers
this with synthetic text matching the observed real wording.

**Correction (2026-08-26):** the original ask above — verify against real
`pdftotext -layout` output — describes a code path that will never actually
run for this client/parser. BMO Premium Business Checking statements arrive
only as photos (confirmed with Sarah); `_extract_text()` (`parsers/bmo.py`
lines 60-97) tries `pdftotext -layout` first but falls through to local OCR
(PyMuPDF + pytesseract) whenever that returns empty, which is always the
case for a photo-wrapped PDF. So the `closing_date` regex runs against
Tesseract OCR output in every real invocation, never against clean digital
`pdftotext` text. The still-open gap isn't "pdftotext vs. hand-typed text" —
it's real Tesseract OCR noise (misread characters, irregular spacing) vs.
the synthetic text `test_bmo_checking.py` matches against, which a
hand-written fixture can't reproduce. To actually close this out: upload a
real photographed `bmo_checking` statement via Mode H (same fixture shape as
`tests/.fixture_cache/bmo_credit_de_anza_*_photo.pdf` for the credit-card
side) and verify `closing_date`/`statement_period` extraction against its
actual OCR output, not against `pdftotext -layout`.

---

## Closed: Architecture Proposal — standardize the parser → report pipeline (complete, 2026-07-14)

Captured 2026-07-07 from a design discussion, not a bug. Motivation:
nearly every duplication bug found and fixed around that time
(`normalize_vendor()` x5, `credit_card_payments` classification x4, three
local `agg()` reimplementations, the balance-tolerance check) had the same
root cause — each parser owned not just PDF extraction but also its own
classification, aggregation, and report-assembly logic, hand-rolled per
bank. That was a structural invitation for the same bug shape to keep
recurring.

Rolled out across every parser with a real fixture between 2026-07-14 and
this entry — see the "Status" sections below for the play-by-play, and
"Rollout playbook" near the end for the final state (only Capital One
remains off the pipeline, blocked on a real fixture existing at all). The
proposal below is preserved as written at the time, as the historical
record of what was proposed before the rollout began.

### Proposed shape: three stages instead of one monolithic parser

1. **Extract** (parser-specific, and *only* this) — PDF text → a list of
   rows in one common shape, replacing each parser's own differently-named,
   differently-shaped attributes (`self.credits`/`self.debits`/`self.charges`/
   `self.payments`/`self.adp_transactions`/`self.credit_card_payments`).
   Proposed row schema: `{date, vendor, raw_description, amount, type}`
   where `type` is one of `credit | debit | check | payment | fee`. Amount
   sign convention needs picking and enforcing consistently — today's
   parsers disagree (BofA stores debits negative, Citi stores them
   positive), which is itself a latent source of bugs like the `abs()`
   normalization already needed in `reconcile_comprehensive.py`'s
   unrecognized-CC-payment flag.
2. **Classify + Aggregate** (one shared implementation) — takes the raw
   rows plus client config (`cc_keywords`/`cc_payment_vendors`,
   `no_aggregate_vendors`/`never_aggregate_vendors`, `payroll_vendors`,
   `transaction_aggregations`) and produces the categorized, aggregated
   buckets (payroll, CC payments, checks, other charges, credits). This is
   where `_is_known_cc_network_payment()`, `_aggregate_by_vendor()`, and
   the three duplicated local `agg()` functions all converge into one
   place.
3. **Report** (already mostly centralized via `parsers/report.py`'s section
   helpers) — renders the aggregated buckets into the printed text report.

### Why this is a different scale of change than anything done today

Every fix landed this session was either a pure extraction (behavior-
preserving by construction) or a small, individually-verifiable behavior
change. This would be a real rewrite of every parser's `generate_report()`.
A lot of genuinely parser-specific business logic currently lives *inside*
those methods, not just "which bucket does this transaction belong to" —
BofA's config-driven `transaction_aggregations` rollups, Wells Fargo's
Square/EDD/IRS payroll special-casing, US Bank's check-number-range
heuristic for payroll checks, Northern Trust's position-based Square
account mapping, Amex's fee-keyword exclusion from Finance Charges. All of
that has to be correctly reinterpreted against the new standard table —
real per-parser design work, not a mechanical move.

### Recommended approach if/when this gets picked up

- Do **not** attempt this as one big rewrite across all 9 parsers.
- Define the standard row schema first (as its own reviewable step).
- Prototype the full three-stage pipeline on **one** parser before touching
  any other — Northern Trust or Citi are likely the simplest starting
  points (fewer buckets, fewer client-config knobs than BofA/Wells Fargo).
  Prove the design holds against that parser's real fixtures before
  generalizing.
- Migrate the rest one parser at a time after that, each verified
  independently against its own real fixtures — same before/after-diff
  discipline used throughout this session.
- Acceptance bar per parser: **byte-identical printed report output** on
  every real fixture that parser has, same as every fix landed today. Not
  "the numbers are right" — the actual rendered text, since that's what
  gets pasted verbatim into bookkeeping work per `CLAUDE.md`.

### Status: Northern Trust prototype complete (2026-07-14)

The three-stage pipeline was prototyped end-to-end on
`NorthernTrustCheckingParser` (`refactor/nt-pipeline-prototype` branch, 5
commits — harness, schema, Extract, Classify, cleanup), phased more finely
than the "Recommended approach" above for lower risk: each commit left the
codebase in a fully working, byte-identical state. New pieces added:

- `tests/dump_report.py` — the byte-identical-report-diff verification tool
  this section's acceptance bar assumed but that didn't actually exist
  before now. Every past fix in the "Closed: Fixed" section below was
  verified by hand (`git stash` + manual `diff`); this makes it repeatable.
- `parsers/row_schema.py` — the standard `TransactionRow` shape. **Sign
  convention decided**: debits/fees negative, credits/payments positive
  (matches Northern Trust's own prior convention). Citi and any other
  parser that stores debits positive will need explicit inversion in its
  own Extract step when migrated.
- `parsers/classify.py` — `classify_checking_rows()`, the shared
  Classify stage, scoped to what Northern Trust actually needs (CC-payment
  classification + Square line-position remapping). Deliberately named
  specific to checking-account statements, not generic — see the module
  docstring for why generalizing further needs a second real caller first.

**Known limitation carried forward**: Northern Trust never calls
`_aggregate_by_vendor()` (no real client config it uses sets an
aggregation-relevant knob), so this prototype validates Extract + Classify
+ Report but **not** the Aggregate stage's dedup behavior. `_aggregate_by_vendor()`
in `parsers/base.py` was left untouched. Recommend **Citi Savings** as the
next parser migrated specifically to prove Aggregate for real, before
`classify.py`'s responsibilities expand to cover it.

**External-consumer constraint discovered and preserved**:
`reconcile_comprehensive.py` reads `getattr(parser, 'credit_card_payments', [])`
directly (independent of `generate_report()`'s text) to drive its
"flag unrecognized CC payment" feature. Any future parser migration must
keep this attribute populated in its existing shape
(`{date, vendor, amount}`, sign per the parser's own convention) — a
report-text diff alone won't catch a regression here, since the report can
render identically even if this attribute's shape changes. Verified for
Northern Trust via `tests/smoke_all_fixtures.py` against its one real
fixture, which exercises the real `reconcile_comprehensive.py --dry-run`
path, not just `generate_report()`.

**One real fixture is not enough to trust as a regression gate on its
own** — Northern Trust's one real fixture has zero CC-payment lines and no
Square-mapped transactions, so it can't exercise either path.
`tests/test_northern_trust_synthetic.py` was added as a belt-and-suspenders
companion (fictional client, no PDF needed) specifically to cover what the
one real fixture can't. Recommend the same treatment — a synthetic
companion test, not just the real fixture(s) — as standard practice for any
parser with only 1–2 real fixtures in `fixtures_manifest.json` (most of
them, per a count taken during this work).

### Status: Chase migration complete (2026-07-14)

`ChaseParser` (`parsers/chase.py`, all three registered formats —
`chase_ink`/`chase_sapphire`/`chase_united` share one class) migrated on
`refactor/chase-pipeline`, 3 commits (synthetic test + real-fixture
baselines, Extract + adapter, cleanup/roadmap/merge) — thinner than
Northern Trust's 5 because no new shared tooling or `classify.py` addition
was needed this time. Verified byte-identical against all 4 real fixtures
in `fixtures_manifest.json` (spanning both statement line formats and two
different client statements — better real coverage than Northern Trust's
one fixture) plus
`tests/test_chase_synthetic.py`.

Findings that matter for future migrations:

- **First real proof of the Aggregate stage surviving the pipeline.**
  Chase's `generate_report()` calls `self._aggregate_by_vendor()` on both
  purchases and interest charges — unlike Northern Trust, which never
  aggregates. `_aggregate_by_vendor()` itself was left untouched in
  `parsers/base.py`; this migration only proves rows flowing through
  `TransactionRow` still feed it correctly. The "prove Aggregate for real"
  item from the Northern Trust status above is now satisfied — Citi Savings
  no longer needs to be prioritized for that specific reason (still a
  reasonable next target on its own merits).
- **Classification can be entangled with extraction, parser-shape
  dependent.** Northern Trust's raw text prints an explicit `"ACH Debit"` /
  `"ACH Credit"` label — real extraction-time signal, letting Classify stay
  cleanly downstream. Chase's lines carry no such label at all: deciding
  payment/credit/charge requires calling `_classify_cc_transaction()`
  (`parsers/base.py`) with both vendor text *and* amount, so a row can't
  even be constructed without classifying it first. `chase.py`'s
  `_extract_rows()` calls the classifier directly, documented inline as a
  parser-shape-dependent wrinkle. **Check this on a per-parser basis** when
  migrating the rest — don't assume every parser's raw text carries an
  NT-style type label.
- **No new `parsers/classify.py` function added.** `_classify_cc_transaction()`
  was already the shared Classify building block (used by Chase and,
  per this file's history, other credit-card parsers too) — there was no
  parser-specific classification logic to peel out the way Northern Trust's
  Square-mapping was. A shared credit-card bucket-shape-adapter (the
  `description`-vs-`vendor` field-naming, the fixed `'PAYMENT - THANK YOU'`
  literal, `str(Decimal)` for charges) is a candidate for `classify.py`
  once a **second** credit-card parser is migrated and its bucket shapes
  are confirmed to actually match Chase's — not before, same
  don't-generalize-from-one-caller discipline applied to Aggregate above.
- Incidentally deduplicated: Chase's two statement-line-format branches
  (single-date/Ink, two-date/Sapphire+United) had identical copy-pasted
  classify+append logic; now both call one shared `_classify_row()` helper.

### Status: Capital One — real fixture now available, four parsing bugs found and fixed (2026-08-13)

A real client's real Capital One Spark statement was reconciled this
session — the first one this parser had ever actually seen (see the
2026-07-14 entry below, superseded by this one). It exposed four separate
bugs from the same root cause: `pdftotext -layout` merges unrelated
two-column page content onto one output line, and the parser searched for
a `$` amount from the start of the whole line instead of anchoring to the
label it just matched.

1. **New Balance silently wrong.** "...may have to pay a $39.00 late
   fee...  New Balance  = $61.35" is one real merged line (left-column
   warning text + right-column Account Summary value). Grabbing the first
   `$` amount on the line read $39.00 instead of the real $61.35 — a
   report that printed BALANCED/PASSED with a materially wrong ending
   balance, not a crash or a visible failure.
2. **Fees Charged same bug**, another merged line, read a nonzero value
   ($61.35, borrowed from an unrelated column) when the real value was
   $0.00.
3. **Transaction table used the wrong column shape.** The real layout is
   per-cardholder tables of `Trans Date | Post Date | Description |
   Amount` — two date columns, not the one the parser's regex assumed.
   The single-date pattern absorbed the Post Date token into what it
   thought was the description, producing garbage rows like a
   transaction "described" as "Apr 11" (the post-date text) instead of
   the real vendor name.
4. **Space-separated negative sign dropped.** One real payment line
   printed the amount as `"- $22.35"` (space between the minus sign and
   the dollar sign); the amount regex required them adjacent, so the
   sign was silently lost and a real payment became a positive-amount
   charge instead.

**Root cause fix**: anchored all summary-value searches to the text
*after* the matched label (not the whole line); added a two-date
transaction pattern tried first, falling back to the original single-date
patterns; widened the amount regex/parsing to tolerate whitespace after a
leading minus sign; added closing-date parsing for the billing-cycle-range
format ("Apr 08, 2026 - May 08, 2026...") this statement uses instead of
"Statement Ending ...", which the parser never had a pattern for either.
Also added `PYMT` alongside `PAYMENT`/`AUTOPAY` to
`_classify_cc_transaction`'s negative-amount payment-keyword list (shared
across all CC parsers) — this statement's own payment line reads "CAPITAL
ONE ONLINE PYMT", which the existing keywords didn't catch.

**Testing**: verified against the real statement (balance math ties
exactly: $22.35 previous + $61.35 charges − $22.35 payment = $61.35 new
balance, matching the PDF's own Account Summary numbers). Added
`tests/test_capital_one_synthetic.py` (7 tests, fictional data reproducing
each bug's exact line shape) since this parser had zero test coverage
before now. Full suite (279 tests) and `pii_scan.py` both clean.

<details>
<summary>Original 2026-07-14 entry (superseded)</summary>

Attempted to start this migration next per the rollout order below, but
found the gap is deeper than "missing `PARSER_MAP`/manifest wiring": **no
real Capital One statement PDF exists anywhere accessible** — not in
`fixtures_manifest.json`, not in the Drive fixtures/statements folders
(confirmed via a live Drive search for any filename containing "apital",
zero hits), and no `capital_one` entries in reconciliation-log history —
even though one client's config lists `capital_one` in its
`statement_types`. Skipped in favor of Citi Savings; the wiring gap noted
in the rollout playbook below still applies whenever a real fixture becomes
available (e.g. a scanned paper/email statement for that client).

</details>

### Status: Citi Savings migration complete (2026-07-14)

`CitiSavingsParser` (`parsers/citi.py` — `CitiCheckingParser`/
`CitiVisaCostcoParser` in the same file untouched, verified unaffected)
migrated on `refactor/citi-savings-pipeline`, 3 commits, same thin shape as
Chase's (no new shared tooling or `classify.py` addition needed). Verified
byte-identical against its one real fixture plus
`tests/test_citi_savings_synthetic.py`.

Findings:

- **Turned out architecturally closer to Northern Trust than to Chase.**
  Citi Savings' transaction lines carry an explicit type keyword (`ACH
  CREDIT`/`DEPOSIT`/`INTEREST`/etc., `ACH DEBIT`/`WITHDRAWAL`/etc., a
  `CHECK NO:` substring) — genuine extraction-time signal, no entangled
  classifier call needed the way Chase required. Confirms the roadmap
  item above ("check this on a per-parser basis") was the right caution —
  it cuts both ways, some parsers are Chase-shaped, some are NT-shaped.
- **The schema's `check` row type was used for the first time** (Northern
  Trust and Chase never needed it). Still routed into the same
  `self.withdrawals` legacy bucket as generic debits, matching current
  behavior — checks aren't a separate bucket in this parser's report.
- **One real fixture, again very thin** (a single `INTEREST` credit, zero
  withdrawals, zero checks, no combined-statement scoping exercised) —
  same synthetic-companion treatment as Northern Trust and Chase applied
  again, now clearly the norm rather than the exception for this codebase's
  fixture coverage.
- **A statement-shape wrinkle worth remembering for future migrations**:
  savings statements can arrive bundled inside a combined checking+savings
  PDF, with the checking section's balances appearing before a `SAVINGS
  ACTIVITY` marker. `statement_date`/`closing_date` are searched *unscoped*
  (can appear on an earlier page), while balances/transactions are scoped
  to start at the marker. This pre-existing scoping logic was left
  untouched and is exactly the kind of parser-specific behavior worth
  checking for before assuming a clean single-pass migration on the next
  parser.

### Status: Citi Checking migration complete (2026-07-14)

`CitiCheckingParser` (`parsers/citi.py` — `CitiSavingsParser`/
`CitiVisaCostcoParser` in the same file untouched, verified unaffected)
migrated on `refactor/citi-checking-pipeline`, 3 commits. The most
structurally complex parser migrated so far — 5 target buckets (`charges`,
`credits`, `adp_transactions`, `credit_card_payments`, `checks`) instead of
2–3 — but still no new shared tooling or `classify.py` addition needed.
Verified byte-identical against its real fixture (unusually rich — already
exercised aggregated charges, the `no_aggregate_vendors` tag mechanism via a
real client's config, checks, ADP payroll, and credit card payments) plus
`tests/test_citi_checking_synthetic.py`.

Findings:

- **A second real case of a config-dependent, vendor-mutating cascade**,
  same shape as Northern Trust's Square line-position remapping: `ACH
  DEBIT` rows run an ADP-keyword check → `no_aggregate_vendors` config tag
  (mutates the vendor string to `vendor|date`, stripped only at render time
  in `report.py`'s `_charges_section()`) → `CREDIT CRD`/`AUTOPAY` keyword
  check, in that exact order — landing in `adp_transactions`,
  `credit_card_payments`, or generic `charges` respectively. Kept
  parser-local in the adapter, same discipline as before: this vendor-
  keyword set is Citi-Checking-specific, not shared with any other parser.
- **A pre-existing, un-fixed duplication surfaced by reading this code
  closely**: the `vendor|date` tag mechanism is a *second*, independent
  "never aggregate this vendor" implementation, separate from
  `_aggregate_by_vendor()`'s own `no_aggregate_vendors`/
  `never_aggregate_vendors` handling in `parsers/base.py`. Not fixed here —
  out of scope for a byte-identical migration — but worth calling out
  explicitly as a real candidate for consolidation whenever the Aggregate
  stage itself gets generalized.
- **Vendor computation is genuinely per-type, not per-config** — worth
  noting for the next parser: `ELECTRONIC CREDIT` keeps the full, unsplit
  vendor-lookahead line while every other type splits on 2+ spaces. A
  parser-shape assumption ("all vendor text gets the same cleanup") would
  have been wrong here; check each type keyword's handling individually,
  don't assume uniformity within one parser.
- Multiple buckets can share one running total (`total_charges` here rolls
  up `charges` + `adp_transactions` + `credit_card_payments` together, not
  per-bucket) — another assumption worth checking per parser rather than
  taking for granted.

### Status: Wells Fargo Credit Card migration complete, checking parser deferred (2026-07-14)

`parsers/wells_fargo.py` has two very differently-shaped classes.
`WellsFargoCreditCardParser` (~167 lines) migrated on
`refactor/wells-fargo-credit-pipeline`, 3 commits — no new shared tooling
or `classify.py` addition needed. `WellsFargoCheckingParser` (~350+ lines)
was deliberately **not** touched this round and needs calling out
explicitly so it isn't mistaken for already covered: continuation-spanning
transactions (a single logical transaction can span multiple physical
lines, accumulated via a `flush()`-closure pattern unlike any parser
migrated so far), column positions that shift *per section header within
one statement* (not once per statement, like the credit card parser's
single `CREDIT_COL_THRESHOLD`), a bespoke ~80-line `_normalize()` override
handling Venmo/Zelle/Square-payroll pattern matching, and — critically —
its credit-card-payment/payroll classification happens
*inside `generate_report()`*, not `parse()`, unlike every parser migrated
so far. That last point means a byte-identical migration of this class
can only touch `parse()`'s credits/debits/checks/bank_fees split;
`generate_report()`'s own re-classification of `self.debits` must stay
untouched to preserve the "Report is never touched" invariant every prior
migration has relied on. Left as its own dedicated future migration.

Findings from the credit card parser:

- **A fourth distinct classification-signal shape**: purely geometric
  (`is_credit_col = len(line.rstrip('\n')) <= CREDIT_COL_THRESHOLD`, raw
  line length against a dynamically-detected column position) — no vendor-
  text inspection needed at all for the primary credit/charge split. More
  "extraction-native" than even Northern Trust's text labels. Alongside
  NT/Citi's keyword-native signal and Chase's classifier-entangled signal,
  this is a third truly distinct shape parsers can take — reinforces
  playbook item 4 below: check each parser's own signal, don't assume any
  prior parser's shape generalizes.
- **A hardcoded (not config-driven) vendor-text business rule inside the
  credit branch** — the `ONLINE PAYMENT|PAYMENT THANK YOU` regex deciding
  payment vs. generic credit — treated the same as Citi Checking's
  hardcoded `'ADP'` check: a Classify-stage decision, adapter-local, even
  though neither is config-dependent. The distinguishing test isn't
  "is this config-driven" but "does deciding the bucket need business-rule
  vendor-text inspection, or is it inherent in the raw text's structure."
- **`normalize_vendor()` is called asymmetrically** — only for the "credit,
  not a payment" case; payments use a fixed literal description, charges
  are never normalized at parse time (that happens later, inside
  `_aggregate_by_vendor()`). Preserved exactly by keeping the call in the
  adapter at the same logical point it fired before.

### Status: WellsFargoCheckingParser's local agg() replaced with the shared aggregator (2026-07-14)

Resolved ahead of the full checking-parser migration, as a standalone
targeted fix (`fix/wells-fargo-checking-shared-aggregation`, one commit) —
not a byte-identical-preserving change like the pipeline migrations, a
deliberate behavior improvement requested explicitly: the local `agg()`
closure in `generate_report()` collapsed by vendor name alone with no
month bucketing, skipped `normalize_vendor()`, and sorted by a bare string
compare. Replaced its 4 call sites with `self._aggregate_by_vendor(...,
date_fmt='%m/%d')` — the explicit `date_fmt` matters, since this parser
stores dates as bare `MM/DD` with no year, and the shared function's
default would still parse correctly via its fallback chain but render a
spurious `/00` year suffix on every aggregated date.

**A real regression surfaced and was fixed in the same commit, not
shipped separately**: `_aggregate_by_vendor()` calls `normalize_vendor()`
internally, but this parser's `flush()` (in `parse()`) already calls it
once at parse time — so aggregated buckets now get normalized *twice*.
Traced every branch of `_normalize()` (`parsers/wells_fargo.py`) for
idempotency before making the change; empirical verification against the
real fixture caught the one branch the trace missed: the Zelle to/from
name-extraction regexes required a trailing `" on"` token that's already
been stripped by the first normalization pass, so a second pass silently
degraded `"Zelle to Jane Doe"` to the generic `"Zelle Payment"` fallback,
losing the name. Fixed by making the regex also match end-of-string
(`(?:\s+on|\s*$)`), so it's idempotent on its own output. Verified via a
byte-identical before/after diff against the real fixture
(`tests/dump_report.py`) and a new regression test
(`tests/test_wells_fargo_checking_agg_synthetic.py`) covering the name
surviving double-normalization, same-vendor-different-months now
rendering as separate rows, same-vendor-same-month still aggregating, and
no spurious year suffix.

**One residual, unverifiable risk remains**: the client-specific
`vendor_rules` config path (`_registry.normalize_vendor()`) inside
`_normalize()` — a rule's `normalize_to` output could theoretically
re-trigger its own `contains` pattern on a second pass, the same failure
shape as the Zelle bug. Not fixed preemptively (would mean auditing every
real client's configured rules, which aren't all available locally) —
if a future Wells Fargo Checking client's report shows a vendor name
degrading to something generic, check this first.

### Status: WellsFargoCheckingParser migration complete — parsers/wells_fargo.py fully closed out (2026-07-14)

Migrated on `refactor/wells-fargo-checking-pipeline`, 3 commits. The most
structurally complex parser migrated in this entire rollout — more so than
Citi Checking's cascade. With this, both classes in `parsers/wells_fargo.py`
are now on the pipeline. Verified byte-identical against the real fixture
(`tests/dump_report.py`) plus `tests/test_wells_fargo_checking_synthetic.py`.

Findings:

- **Transactions spanning multiple physical lines** — no parser migrated
  before this one had this shape. A date line opens a transaction; blank-
  amount date lines get their amount from a later continuation line;
  `flush()` fires on the *next* date line or `'Totals'`. `_extract_rows()`
  keeps this as one structurally unchanged pass (the inner `flush()`
  closure, continuation handling, and column tracking all stay together) —
  only its final action changed, from direct bucket-append to building a
  `TransactionRow`.
- **Column positions shift *within* one statement**, not just between
  statements — `dep_col`/`deb_col` are genuinely mutated mid-loop as later
  section headers are crossed. This is a stronger version of Chase's
  "can't split metadata from transaction extraction" lesson: here it's not
  just ordering that matters, it's *live mutable state* threading through
  the whole pass. Any future parser with dynamically-updating extraction
  state needs the same "don't split the loop" treatment.
- **Normalization couldn't be deferred to aggregation** (unlike Chase/Citi)
  — `checks` and `bank_fees` never go through `_aggregate_by_vendor()` at
  all (checks render individually, bank fees are summed but never
  rendered as a list), so `self._normalize()` had to stay called at parse
  time, at the exact point it fired before. A reminder that "defer
  normalization to aggregation" (the Chase/Citi pattern) is only safe when
  *every* bucket a row can land in actually goes through the aggregator —
  check this per parser before assuming it generalizes.
- **The same cleanup regex can legitimately run twice, at two different
  text states, and that's not accidental duplication** — check-payee
  cleanup runs once on raw extracted text and again inside `flush()` on
  normalized text. Preserved both call sites rather than consolidating —
  worth remembering this rollout has now found *both* directions of this
  pattern: real accidental duplication (Citi Checking's `agg()` vs the
  no-agg tag) and legitimate intentional redundancy (this one). Don't
  assume a repeated pattern is always a bug to fix.
- **`TransactionRow` has no field for "two pieces of who-information"** —
  checks here carry both a payee and a check number (unlike Citi
  Checking's checks, which have no payee at all). Resolved by repurposing
  fields the same way Citi Checking did, just inverted: `vendor` = payee,
  `raw_description` = check number. Not a schema change — the schema
  stays deliberately minimal; parser-specific two-piece data gets
  repurposed into existing slots with a clear docstring, not a new field,
  until a *third* parser needs the same shape and the pattern is proven
  common enough to formalize.

### Status: BofA Credit Card migration complete, Checking/Savings deferred (2026-07-14)

`BankOfAmericaCreditCardParser` (`parsers/bofa.py`, ~195 lines) migrated on
`refactor/bofa-credit-pipeline`, 3 commits. `BankOfAmericaCheckingParser`
(~536 lines) and `BankOfAmericaSavingsParser` (inherits `parse()` from
Checking, overrides only `generate_report()`) are deliberately **not**
touched — deferred to their own future migration, same two-step pattern
used for Wells Fargo. Verified byte-identical against both real fixtures
for this format plus `tests/test_bofa_credit_synthetic.py`.

Findings:

- **A fifth classification-signal shape: section-based document state.**
  Three mutually-exclusive states (`in_payments`/`in_charges`/
  `in_credits_section`) toggle on section-header text markers as the loop
  scans — extraction-native (no vendor-text inspection needed to know
  *which section* a line is in), structurally similar in spirit to Wells
  Fargo Checking's dynamic column tracking but signaled by text headers
  instead of geometry.
- **A hybrid case**: within the payments/credits section specifically, a
  second-level split is classifier-entangled exactly like Chase —
  `_classify_cc_transaction()` (the same shared classifier Chase and
  Capital One already use) decides payment vs. genuine credit, and can't
  be deferred to the adapter without already knowing the type. First
  parser to combine a structural first-level signal with a classifier-
  entangled second level.
- **`self.charges` has a genuinely mixed sign convention — the first
  parser in this rollout where the usual "force negative, `abs()` back in
  the adapter" pattern would have been actively wrong**, not just
  unnecessary. `self.payments`/`self.credits` always store `abs(amount)`,
  but `self.charges` stores the *raw signed* regex match with zero
  forcing. Applying the usual pattern would have silently flipped
  genuinely negative charges (in-section merchant adjustments) positive —
  caught by reading the code closely before writing any migration code,
  not by a failing test. The row carries the exact raw signed amount
  through unchanged instead. **Lesson for future migrations**: check
  whether a bucket's sign convention is uniform before assuming the
  standard sign-flip pattern applies — this one wasn't, and forcing it
  would have corrupted data invisibly (the byte-identical check would
  still have caught it before merge, but it's a reminder the "just flip
  and abs()" pattern is a default, not a law).
- **A real, pre-existing bug found by reading closely, not by testing**:
  `self.fees` is used (`self.fees += ...`) but never initialized —
  logged as its own root-cause item near the top of this document (not
  fixed here, confirmed dormant against both real fixtures).

### Status: BofA Checking/Savings migration complete — parsers/bofa.py fully closed out (2026-07-14)

`BankOfAmericaCheckingParser` migrated on `refactor/bofa-checking-pipeline`,
3 commits. `BankOfAmericaSavingsParser` inherits `parse()` unchanged from
Checking (only overrides `generate_report()`), so this single migration
covers both real fixture formats — confirmed by byte-identical diffs
against all 4 real fixtures (2 checking, 2 savings). With this,
`BankOfAmericaCreditCardParser` (done previously) and
`BankOfAmericaCheckingParser`/`SavingsParser` (done here) mean
`parsers/bofa.py` is now fully on the pipeline, same milestone as
`parsers/wells_fargo.py` and `parsers/citi.py` (Visa Costco pending)
earlier in this rollout.

Findings:

- **The most intricate `parse()` migrated so far** — three-way section
  state (deposits/withdrawals/checks) combined with multi-line
  continuation accumulation via a `current_date`/`current_desc`/
  `current_amount` triple, where *every* section-transition and closing
  marker flushes the pending transaction using the state *as it was
  before* the transition — order-of-operations-critical in a way that
  compounds Chase's "can't split the loop" lesson with Wells Fargo
  Checking's "live mutable state threading through the pass" lesson.
- **Checks are parsed on a completely different code path from
  deposits/withdrawals within the same method** — no continuation
  accumulation at all, immediate single-line `re.findall` append. A
  reminder that "how transactions are parsed" isn't necessarily uniform
  across buckets *within* one parser, let alone across parsers — check
  each bucket's actual mechanics, not just the parser's as a whole.
- **Confirms the BofA-family-wide "never force a sign" convention** across
  a second class now (first seen in `BankOfAmericaCreditCardParser`'s
  charges bucket) — credits, debits, and checks all store whatever signed
  value the statement's own text used, with zero `abs()`/normalization at
  extraction time. This is now a confirmed *family* pattern, not a
  one-off — worth checking for in any future BofA-adjacent parser work.
- **A structural (not vendor-text) skip filter checks the client's own
  name appearing in a continuation line** — `if self.client_name and
  self.client_name in line: continue`. Preserved exactly; this is
  extraction-native (uses parser state, not a business-rule keyword list),
  so it stayed in `_extract_rows()`, not deferred to an adapter.
- `generate_report()` here is the most elaborate in the entire rollout
  (ADP/online-banking-transfer/CC-payment/`transaction_aggregations`
  classification, plus reconciliation-log-CSV-driven "pending" CC-payment
  tagging) — entirely untouched, confirming the "Report never touched"
  boundary holds even for the most complex case encountered.

### Status: Amex Checking migration complete, Amex (credit card) deferred until the next status entry below (2026-07-14)

`AmexCheckingParser` migrated on `refactor/amex-checking-pipeline`, 3
commits, byte-identical against its one real fixture. `AmexStatementParser`
(credit card, ~285 lines — cardholder-aware dynamic regex, two-pass
Payments/Credits-then-Charges structure, value-based dedup cleanup) is
**not** migrated in this entry — deliberately deferred in favor of the
smaller Checking class this round, per the reordering request to do Amex
before Citi Visa Costco. See "Status: Amex (credit card) migration
complete" below for its own migration, done as a separate follow-up.

Findings:

- **First parser in the rollout where `generate_report()` calls
  `self.parse()` itself** (`def generate_report(self, ...): self.parse()`),
  rather than relying on the caller having already called `parse()` once.
  This makes `parse()`'s existing idempotency-reset block (zeroing
  `self.credits`/`self.debits`/`self.checks`/`self.interest_earned`/
  balances/`statement_date`/`account_number` at the top) load-bearing in a
  way it wasn't for any prior parser — `_rows_to_legacy_shape()` appends to
  those lists, so without the reset a second `parse()` call would double
  every transaction. Preserved exactly, untouched, ahead of the new
  `_extract_rows()`/`_rows_to_legacy_shape()` calls. Covered directly by a
  synthetic test that calls `parse()` twice and asserts identical results.
- **`interest_earned` is a running scalar total, not a row-shaped bucket**
  — interest-deposit lines never appear as individual line items in the
  rendered report, only accumulate into `self.interest_earned`. Treated the
  same as `self.service_fees`/`self.finance_charge` in other parsers:
  accumulated as a direct side effect inside `_extract_rows()`, never
  converted to a `TransactionRow`. This is a scoping decision about what
  counts as "a row" at all, not a schema change — worth checking for on
  future parsers with a similar "summary total, not a transaction" field.
- **Classification is extraction-native, no classifier entanglement** —
  `is_credit`/`is_debit` come directly from text labels literally printed
  on the transaction line (`': CREDIT'`, `': DEBIT'`, `'INTEREST DEPOSIT'`,
  `'WIRE TRANSFER DOMESTIC INCOMING'`, `'CHECK: WITHDRAWAL'`), the same
  NT/Citi-style shape, not Chase's.
- **Sign convention is the Citi/Chase-family "always positive, direction =
  bucket membership"** — not the BofA family's "preserve raw sign."
  Standard sign-flip-then-`abs()`-in-adapter pattern, no special handling.
- A post-loop cleanup filter (`self.debits = [d for d in self.debits if
  'CHECK' not in d['description'].upper()]`) removes check-labeled debits
  that would otherwise double-count against the `Checks Paid Summary`
  section — a batch cleanup over the already-built legacy list, so it
  stayed in `parse()`, running after `_rows_to_legacy_shape()`, untouched.

### Status: Amex (credit card) migration complete — parsers/amex.py fully closed out (2026-07-14)

`AmexStatementParser` migrated on `refactor/amex-statement-pipeline`, 3
commits, byte-identical against all 4 real fixtures (`amex_bravo`,
`amex_charlie`, `amex_delta_west_annual_fee`,
`amex_delta_west_late_fee` — the most of any parser in this
rollout except Chase). With `AmexCheckingParser` (done in the entry above)
also migrated, `parsers/amex.py` is now fully on the pipeline, same
milestone as `parsers/wells_fargo.py` and `parsers/bofa.py`.

Findings:

- **Two independent sequential passes over `lines`, not one combined state
  machine** — the first parser in this rollout with that shape. A
  Payments/Credits pass scans *all* of `lines`; a separately-scoped Charges
  pass scans only `lines[charges_start:]` (from the standalone `"New
  Charges"` header onward), deliberately bounded because the earlier
  Payments/Credits block has an inline-cardholder-prefix shape that would
  mis-split under the Charges pass's trailing-junk stripper. `_extract_rows()`
  keeps both as separate sub-passes rather than fusing them into one state
  machine — they scan different line ranges for different reasons, and
  fusing them would have obscured that the first pass is (today,
  unintentionally — see the new "Open" item above) unscoped.
- **The Charges pass is classifier-entangled** (calls
  `self.normalize_vendor()` then `_classify_cc_transaction()` to decide
  credit vs. charge), same shape as Chase and
  `BankOfAmericaCreditCardParser`'s payments section — classification
  happens in `_extract_rows()`, can't be deferred to the adapter. The
  Payments/Credits pass, by contrast, is extraction-native (payment
  keywords / negative-amount sign alone decide type, no classifier call) —
  a reminder that a single parser can mix both shapes across its own
  different sections, not just across different parsers.
- **`cardholder` needed a `TransactionRow` overflow slot** — `self.charges`
  carries a `cardholder` field (set by standalone cardholder-name header
  lines in the Charges section, persisting via `current_cardholder` state
  until the next header) that `TransactionRow` has no dedicated slot for.
  Reused `raw_description` for it, the same overflow-slot precedent used
  for check numbers in Citi/Wells Fargo/BofA Checking.
- **Confirmed the Citi/Chase-family "always positive" sign convention** for
  the charges bucket — *not* `BankOfAmericaCreditCardParser`'s mixed-sign
  convention, despite both being credit-card "charges" buckets. Amex's
  Charges pass explicitly routes any negative amount to `self.credits`
  before it can reach `self.charges`, so the bucket is always positive by
  construction; BofA's charges section can contain an un-flagged negative
  adjustment line with no such routing. A reminder that "charges bucket"
  isn't itself a fixed sign convention across parsers — check each one.
- **Discovered (not introduced, not fixed) a pre-existing double-counting
  bug**: the unscoped Payments/Credits pass and the scoped Charges pass
  both independently match a negative-amount line inside the Charges
  section, producing the same credit twice. Found via synthetic test
  construction (none of the 4 real fixtures happen to contain such a line)
  — logged above under "Open: Needs Root Cause Fix", preserved
  byte-identically by this migration since both passes still scan exactly
  the same lines they did before.
- **All 3 real fixture clients (`bravo`, `charlie`, `delta west`)
  happen to have cardholders configured** — none exercises the
  no-cardholders-configured fallback (`cardholder_pattern = None`,
  `_cardholder_inner = '(?!)'`). Added synthetic coverage for it
  specifically, since it's likely the *more* common case across the rest
  of the client base, not an edge case.

### Status: Citi Visa Costco migration complete — Architecture Proposal rollout complete (2026-07-14)

`CitiVisaCostcoParser` migrated on `refactor/citi-visa-costco-pipeline`, 3
commits. This was the last parser on the rollout: `parsers/citi.py`,
`parsers/wells_fargo.py`, `parsers/bofa.py`, and `parsers/amex.py` are now
all fully on the Extract/Classify/Report pipeline. **Capital One** remains
the sole holdout, deferred indefinitely pending a real fixture (see status
above) — not part of "complete" above, but not schedulable either.

While scoping this migration, found and fixed **separately** (own branch,
own commit, merged to `main` ahead of the pipeline work) a real crash bug:
`parsers/citi.py` never imported `_classify_cc_transaction`, so
`_store_transaction()` raised `NameError` on any transaction line that
matched far enough to reach it. Confirmed two historical `recon_log.json`
entries (both logged `CLEAN`, `$0.00` difference) are consistent with this
bug going undetected — the `_add_missing_row()` balance-padding mechanism
makes an empty parse look reconciled regardless of whether real line items
were ever captured. Re-running reconciliation for those two statements
against the fixed parser was deferred as a separate follow-up task, not
folded into either the patch or this migration, per the user's direction —
re-processing real client statements is a Mode D/E workflow action, not a
code-patch or refactor side effect.

Findings:

- **The real fixture provides almost no coverage of the transaction-
  extraction loop itself** — the inverse of every other migration in this
  rollout. `citi_visa_costco_echo` is OCR-garbled badly enough that no line
  ever reaches the transaction-classification call site, before or after
  this migration (confirmed both ways via `tests/dump_report.py`, same
  near-empty output each time). The 14-test synthetic suite added in
  Commit 1 was the *primary* verification here, not a gap-filler — worth
  remembering for any future parser whose only real fixture is a heavily
  scanned/OCR'd statement.
- **One long, single-pass, deeply stateful loop with 4 fallback shapes** —
  more branches than any prior parser (inline date+vendor+amount,
  amount-only continuation, vendor+amount-continuation-with-no-date, and a
  malformed-partial-date payment fallback), all sharing
  `pending_date`/`pending_vendor` state. Stayed as one sequential scan in
  `_extract_rows()`, same category as BofA Checking's continuation
  accumulation and Amex Statement's Charges pass — just with more
  branches to keep intact.
- **A classifier-entangled helper called from 4 separate sites** —
  `_store_transaction()` was called from all 4 fallback branches, not just
  one. Converted into a nested closure (`_make_row()`) inside
  `_extract_rows()` rather than an instance method, so all 4 call sites
  stayed textually identical (`_make_row(...)` in place of
  `self._store_transaction(...)`) instead of needing four different
  row-building patterns inlined separately.
- **Heavy OCR-repair preprocessing folded into the Extract stage** —
  `fix_ocr_line()`'s ~14 chained regex substitutions are pure input
  transformation with no business logic, and nothing outside the
  transaction loop consumes the OCR-fixed lines (metadata/balance
  extraction upstream reads `raw_lines` directly) — so it moved into
  `_extract_rows()` wholesale, unchanged.
- **No balance-verification block at all** — unlike every other parser in
  this rollout, `generate_report()` here has no `_balance_check`/
  `_is_balanced` call, confirmed directly (no "Balance verification:
  PASSED" line ever prints). The synthetic test asserts on the rendered
  summary figures instead, since there's no pass/fail line to check.
- **Sign convention is the Citi/Chase-family "always positive"** — every
  bucket stores `abs(amount)` regardless of type, consistent with
  `CitiCheckingParser`/`CitiSavingsParser` (already migrated earlier in
  this rollout) and unlike BofA's mixed-sign charges bucket.

### Status: `CitiVisaCostcoParser` transaction-row bug fixed (2026-07-30)

Follow-up to the balance-header fix earlier the same day (#37, above): on
the same real JoJo Hair Studio statement (closing 07/20/26), `_extract_rows()`
undercounted purchases by $763.77 and dropped the full $1,776.47 of payments
to $0. Root cause was two independent bugs, not one:

1. **Amount-before-date-line displacement** — on a `pdftotext -layout`
   two-cardholder statement, a long vendor-description line can push a
   transaction's dollar amount onto its own line *above* the date+description
   it belongs to, rather than trailing it (e.g. an Apple.com charge's amount
   is immediately followed by a standalone `$493.75` line, then *that*
   amount's actual `06/22  COMCAST/XFINITY ...` row below it, with no amount
   of its own). The old loop only ever looked *backward* for a pending
   date+vendor to attach a bare amount line to; an amount with nothing
   pending before it was silently dropped. Fixed by adding a forward
   lookahead: a bare amount line with no backward-continuation state peeks
   past blank lines for the next line; if that line has a date and no
   amount of its own, the value is deferred (`pending_lookahead_amount`) and
   consumed when that line is reached. Same mechanism fixed the identical
   pattern in the Payments section (`-$1,330.03` displaced above its
   `07/14  ONLINE PAYMENT, THANKYOU` row).
2. **Partially letter-spaced keywords broke classification, not just
   display** — `fix_ocr_line()`'s despacing regexes only fired on a run
   where *every* letter of a word was individually spaced, at exactly
   5/6/7 letters. Two real lines were only *partially* spaced ("ONLINE
   PAY M E N T, THANK YOU", "A U T O PAY ... AUTO-PMT"), which the fixed
   list never matched, so `_classify_cc_transaction()`'s `'PAYMENT' in v`
   check failed and both a real online payment and the AutoPay debit line
   landed in `credits` instead of `payments`. Generalized the despacing
   regex to any run of 3+ individually-spaced letters (was hardcoded to
   3 fixed lengths) — but even after despacing, a single ordinary-looking
   space can be left between two now-recombined fragments ("PAY" + "MENT"),
   indistinguishable from a real word boundary at the regex level. Fixed
   the actual classification risk at its source instead:
   `_classify_cc_transaction()` now also checks keywords against a
   whitespace-stripped copy of the vendor text, and gained an explicit
   `AUTOPAY` keyword (gated on a negative amount, same as `PAYMENT`) since
   Citi's own AutoPay debit line never spells out "PAYMENT" in full.

**Verified**: both real fixtures this parser has. `citi_visa_costco_jojo`
(the older, still heavily OCR-mangled real fixture) — the before/after
diff is *not* byte-identical, but the change is a correctness fix, not a
regression: all 6 "ONLINE PAY M E N T" payment rows on that fixture had the
exact same misclassification bug (`Payments: $0.00` / `Credits: $5,366.74`
before this fix, `Payments: $5,306.18` / `Credits: $60.56` after) — a
real, previously-undiscovered defect this fix also resolves there. Checked
`recon_log.json` and `reconciliation_log.csv` for a historical entry
covering that fixture's statement period (03/22–04/19/26) per CLAUDE.md's
patch-fix policy: none exists for JoJo under either the `citi_costco` or
`citi_visa_costco` account-type key, so this misclassification does not
appear to have reached a real reconciled statement — flagged to the user
rather than assumed clean, since the fixture's provenance (was it ever run
through a real reconciliation under some other key?) isn't fully known from
the logs alone.

Second verification point: the real 07/20/26 statement PDF itself,
cross-checked against the verified-to-the-penny `manual_statements.json` →
`jojo_citi_jul2026` entry (that statement's actual reconciliation, already
`DONE` in `recon_log.json` — this fix doesn't touch it). Post-fix parser
output matches that ground truth exactly: `Previous Balance $446.44`,
3/3 payments totaling $1,776.47, 0 credits, 29/30 charges totaling
$5,158.17. The one uncaptured charge (`07/18/26  REPUBLIC SERVICES TRASH`,
$270.02) has no recoverable dollar amount anywhere in the PDF's text layer
on either `pdftotext -layout` or plain `pdftotext` output, across a page
break — not a parser bug, the text genuinely isn't there (likely an
image/overlay artifact in the source PDF). `_add_missing_row()` surfaces
this correctly as a `*** MISSING — enter manually ***` line for the exact
remaining $270.02, so the report still balances to the statement's real
`New Charges` total ($5,428.19) rather than silently under-reporting.

Added 5 new synthetic tests (`CitiVisaCostcoOrphanedAmountAndSpacingTest` in
`tests/test_citi_visa_costco_synthetic.py`) covering both the charge- and
payment-side lookahead, the partially-spaced PAYMENT keyword, the bare
AUTOPAY line, and that a two-cardholder subtable structure doesn't bleed
state across sections. Full suite (335 tests) and `pii_scan.py` both clean.

**Follow-up, same day: added the missing balance-verification block.**
Dry-running `reconcile_comprehensive.py` against the real 07/20/26 statement
directly (not just calling the parser in isolation) surfaced a separate,
pre-existing gap: `CitiVisaCostcoParser.generate_report()` was the only
parser in the whole rollout with no `_balance_check`/`_is_balanced` call at
all (confirmed in this file's own migration notes above), so it never
printed a `✓ PASSED`/`✗ FAILED` marker. `reconcile_comprehensive.py`'s
generic CLI gate treats a report with no marker at all as a failure
(`no_marker`, same gate that exists specifically because a report with no
marker once let a real run silently log $0 payments/$0 charges as
"succeeded") — so this statement type could never pass the normal flow
without `--force`, independent of whether extraction was correct. Almost
certainly why the 07/20/26 statement went through Mode G manual entry in
the first place rather than auto-parsing, even after the fix above.

Added the same `calc`/`_is_balanced`/`_balance_check` pattern every other
parser uses: `calc = previous_balance - payments - credits + charges +
finance_charge`, checked against `new_balance`. Deliberately computed
against the *raw* extracted `total_charges`, captured before
`_add_missing_row()`'s padding below it — checking the padded total would
make the check trivially pass whenever the gap happened to be covered by
the statement's own "New Charges" subtotal (`statement_charges`), which is
exactly the failure mode this check exists to catch.

Neither real fixture currently reaches PASSED with this check — not a
regression, both were already known-bad for unrelated reasons: the older
`citi_visa_costco_jojo` fixture is heavily OCR-garbled (`calc` off by
~$1,318, consistent with this file's existing notes on that fixture's
extraction quality) and has no matching `recon_log.json` entry at all (see
above — its provenance was already unclear before today); the 07/20/26
statement has the one genuinely-unrecoverable `REPUBLIC SERVICES TRASH`
line, so it's expected to keep showing FAILED until that line is filled in
by hand. Both correctly show `✗ FAILED` now instead of silently passing
through `--force` with no signal either way — a strict improvement even
though neither happens to demonstrate the PASSED path. Added dedicated
synthetic coverage instead (`CitiVisaCostcoBalanceCheckTest`, 3 tests) with
hand-built figures constructed to reconcile (or deliberately not) on
purpose, including one modeled directly on this statement's own real
numbers to confirm the check would have caught the original bug. Full
suite (338 tests) and `pii_scan.py` both clean.

### Rollout playbook

**Nothing scheduled.** The Architecture Proposal rollout is complete —
every parser with a real fixture is on the Extract/Classify/Report
pipeline. Only **Capital One** remains off it, blocked on a real fixture
existing anywhere accessible (manifest, Drive, reconciliation-log
history) — confirmed absent as of this writing (see status above). If one
becomes available, the same 3-commit branch pattern applies:

1. Same acceptance bar as every migration in this rollout, using
   `tests/dump_report.py`: byte-identical `generate_report()` output on
   every real fixture that parser has, plus a synthetic companion test for
   anything the real fixture(s) can't exercise. If the only real fixture
   turns out to be OCR-garbled/scanned (as happened with Citi Visa
   Costco), expect synthetic tests to carry most of the verification
   weight, not just fill narrow gaps.
2. Each migration gets its own branch, following the same
   one-branch/multi-phase-commit pattern as every parser in this rollout —
   never two feature branches open at once, per `CLAUDE.md`'s
   branch-hygiene rule.
3. Before assuming a parser's Extract stage can defer classification the
   way Northern Trust's, Citi Savings', and Citi Checking's did, check
   whether its raw statement text actually carries an independent
   type-label signal — Chase's didn't, and that changed the shape of its
   migration (see "Status: Chase migration complete" above). Check this per
   parser, not by analogy to the last one migrated.
4. Config-dependent, vendor-mutating cascades (Northern Trust's Square
   remapping, Citi Checking's ADP/no-agg-tag/CC-payment dispatch) go in the
   adapter, parser-local, no new `classify.py` function — until a second
   parser is found that genuinely shares the *same* keyword set/logic, not
   just the same shape of problem.
5. `cc_keywords` vs `cc_payment_vendors` naming stays unresolved — Northern
   Trust's `or`-fallback (`config.get('cc_keywords', []) or
   config.get('cc_payment_vendors', [])`) was preserved as-is in
   `classify.py` rather than picking one canonical name. Resolve this once
   `classify.py` has more than one caller, not with a sample size of one.

---

## Closed: Fixed

- **`adp_payroll_departments.py` silently dropped ADP's "Miscellaneous"
  deduction tag, throwing the journal out of balance by that exact
  amount — fixed 2026-12-20.** `parse_company_totals()` only recognized
  two named deduction tags ("Medical pre-tax 1" and "CalSavers Roth") out
  of the "PayFrequencyTotals:Biweekly" aggregate block; any other
  deduction category ADP prints there had no corresponding credit line
  in the journal at all, so it just vanished — debits (gross pay +
  employer tax) no longer matched credits (net pay + taxes + the two
  known deduction types).

  **Found via**: a real De Anza Appliance Parts & Service payroll run,
  check date 10/30/2026 — one employee's check had a `Miscellaneous
  $72.00` deduction line, and the generated journal came back `OUT OF
  BALANCE by $72.00`. Same bug class as the "new earnings category"
  fix documented elsewhere in this file (MP Cheng's "Vacation" category,
  `adp_payroll_details.py`) — unrecognized ADP labels silently dropped
  instead of surfaced — but on the deductions side this time, and for a
  different format module.

  **Root cause fixed**: `parse_company_totals()` now also extracts the
  `Miscellaneous` tag's total from the aggregate block. Unlike the
  earnings-category fix (which sums an unknown category into gross wages
  automatically), this is **not** merged into an existing account —
  asked the user, and the answer was to keep it separate until its real
  nature is known (could be a garnishment, a loan repayment, a one-off
  correction — not guessable from the PDF alone). `run_adp_payroll_departments()`
  posts it to a new `misc_deduction_account` config key (added for
  De Anza as `"2200 · Current Liabilities · Misc Deduction
  (Unclassified)"` — a dedicated, easy-to-find holding account pending
  manual reclassification) and prints a note asking for it to be
  verified. If a client has no `misc_deduction_account` configured, the
  amount is dropped with a loud `⚠️` warning (same pattern as the existing
  `workers_comp_account` fallback) rather than guessing an account —
  the journal is left out of balance on purpose so it can't be missed.

  Regression coverage: `tests/test_adp_multi_journal_wiring.py`'s new
  `AdpPayrollDepartmentsMiscDeductionTest` (2 tests) — one confirms the
  journal balances and the deduction posts to the configured account,
  the other confirms the old out-of-balance-with-warning behavior when
  no account is configured (covering every other `adp_payroll_departments`
  client, which don't have this key yet).

  **Follow-up fix, same day**: the user asked for the deduction's memo to
  name which employee it belonged to (rather than a generic
  "needs classification" line), which led to a second real bug —
  `parse_misc_deductions()` (added for this) reused the existing
  camelCase name-splitting logic from `parse_individual_checks()`, and
  verifying against the real fixture (per the real-fixtures-over-synthetic
  testing policy — this would never have been caught by synthetic data
  alone) showed it mangling an all-caps employee name down to a single
  letter (e.g. "O Fatai" instead of "Ofah Fatai") — the camelCase splitter
  matched every capital letter of an all-caps first name as its own
  one-letter "word", then the "drop a trailing single-letter middle
  initial" step chewed the result down to just the first letter. Fixed by
  extracting the shared formatting logic into `_employee_name_from_raw()`,
  which now checks first *and* last name for being all-caps and
  title-cases them as whole words instead of running them through the
  camelCase splitter — used by both `parse_individual_checks()` (check
  memos) and the new `parse_misc_deductions()`. The Miscellaneous credit
  row now attributes to the specific employee by name (falling back to one
  unattributed row for the company-wide total if the per-employee amounts
  don't reconcile exactly with it, rather than risk posting a wrong
  split). 5 new tests in `EmployeeNameFromRawTest` cover camelCase,
  all-caps-both, all-caps-first-only, single-word, and no-comma inputs.

- **`append_payroll_log()`/`append_digest_log()` were skipped entirely
  (not even logged as `IN_PROGRESS`) on a non-interactive/declined QB
  confirmation, in four payroll format modules — fixed 2026-12-07.**
  `payroll_clients/adp_payroll_tipped.py`, `adp_payroll_departments.py`,
  `square_payroll.py`, and `adp_labor_distribution.py` each guarded the
  entire `append_payroll_log(...); append_digest_log(...);
  archive_payroll_pdf(...)` block behind `if _qb_confirm(...):` — so when
  `_qb_confirm()` auto-answered "later" (every run in this chat environment:
  `BOOKKEEPING_NO_PROMPT` set or `stdin` not a tty, see the still-open entry
  below), nothing was written to `payroll_log.csv` or `recon_log.json` at
  all, despite the pipeline's own printed message claiming "log written,
  sheet update deferred." A real `IN_PROGRESS` row never appeared for the
  human to later mark done with `mark_clean.py` — the run just vanished.

  **Found via**: Paintbox Hair Studio's 11/13/2026 `adp_payroll_tipped` run
  — computed a correct, BALANCED $8,300.51 journal entry, printed
  "log written," but `payroll_log.csv` had no new row.

  **Root cause**: these four modules never picked up the fix already
  applied (PR #65) to `adp_payroll_professional.py`,
  `adp_payroll_details.py`, and `adp_payroll_1099.py`, which call
  `confirmed = _qb_confirm(...)` once and then **always** call
  `append_payroll_log(..., confirmed=confirmed)` /
  `append_digest_log(..., confirmed=confirmed)` unconditionally — those
  functions are *designed* to always write (status `IN_PROGRESS` when
  `confirmed=False`, `DONE` when `confirmed=True`; see their own
  docstrings in `payroll_clients/base.py`) and only `archive_payroll_pdf()`
  is meant to wait for confirmation.

  **Fixed**: applied the identical pattern to all four remaining modules.
  `adp_labor_distribution.py` needed one adjustment for its two-division
  shape (Agency/Div 50 + Admin/Div 10, each with its own independent
  `_qb_confirm()` call): both divisions now always log, each with its own
  `confirmed` value, instead of the old all-or-nothing `if agency_confirmed
  and admin_confirmed:` gate that silently logged *neither* division on
  partial confirmation; `archive_payroll_pdf()` (one shared source PDF for
  both divisions) still waits for both.

  Regression coverage: new `tests/test_payroll_confirm_gating.py` (6
  tests covering `adp_payroll_tipped`/`adp_payroll_departments`/
  `square_payroll`, confirmed and not-confirmed branches each, isolating
  the gating control flow from parsing with canned stand-ins — verified to
  fail against the pre-fix code and pass against the fix). Also found and
  fixed two existing tests in `tests/test_adp_multi_journal_wiring.py`
  that had encoded the *old, buggy* behavior as the expected result
  (`test_qb_confirm_false_skips_logging` asserted nothing should log when
  declined; `test_only_agency_confirmed_logs_only_agency` asserted neither
  division should log on partial confirmation) — rewrote both to assert
  the correct contract (always log; `confirmed` reflects each call; no
  archiving until confirmed).

  **Historical backfill — not resolved, needs Sarah's input**: this bug
  causes a *silent, traceless* drop (no log row at all), so it can't be
  detected by scanning `payroll_log.csv`/`recon_log.json` for bad values
  the way a parser bug can — there's nothing there to find for a run that
  never got logged. The three real clients on the newly-fixed formats are
  `de_anza` (`adp_payroll_departments`), `duran_hcp`
  (`adp_labor_distribution`), and `needles_studio` (`square_payroll`).
  Their most recent `payroll_log.csv` rows predate this fix (de_anza:
  8/21/2026; duran_hcp: 7/24/2026, logged 2026-11-08; needles_studio:
  7/7/26) with no newer rows despite biweekly cadences that imply several
  payroll periods since — consistent with either "no chat-based run was
  attempted for these clients in that window" (nothing to backfill) or
  "a run was attempted, computed, and silently dropped" (needs the source
  PDF re-run). Can't be distinguished from the logs alone — flagging to
  Sarah to confirm whether any De Anza/Duran HCP/Needles Studio payroll
  PDFs were ever uploaded to a chat session since those dates and never
  resulted in a logged entry.

- `drive_archiver.py`'s dry-run path crashed when a client/account-type's
  Drive folder didn't exist yet — fixed 2026-08-24. `_find_or_create_folder()`
  returns a placeholder id (`f"DRY_RUN_FOLDER_{name}"`) when a folder is
  missing and `dry_run=True`; `archive_statement()` guarded its own
  `_file_exists()` call against that placeholder but unconditionally called
  `_prune_old_statements(service, account_id, keep=2, dry_run=True)` right
  after, which queried Drive with the fake id as a real folder id and raised
  an uncaught `HttpError: 404`. Took the "push the check inside
  `_prune_old_statements`" option from this entry's own writeup (safer than
  repeating the guard at every call site, and covers `archive_fixture()`'s
  separate dry-run path too, which was never audited for the same gap):
  added `if folder_id.startswith("DRY_RUN_"): return` at the top of
  `_prune_old_statements()`, before it ever calls `_list_files()`.
  **Testing**: called `_prune_old_statements(None, "DRY_RUN_FOLDER_...",
  dry_run=True)` directly — passing `service=None` means any code path that
  still touched `service` would crash immediately with `AttributeError`, so
  reaching the printed "no crash" line proves the guard short-circuits
  before any Drive call. Re-ran the exact crashing case from this entry
  (`python3 drive_archiver.py --dry-run tests/.fixture_cache/usbank_checking_duran.pdf
  "Duran Human Capital Partners Inc" usbank_checking`) — no crash. Full
  suite: 353 passed.

- `adp_payroll_professional.parse_admin()` silently dropped unrecognized
  earnings categories — fixed 2026-08-11, same session that found it. Gave
  `parse_admin()` the same shape as `adp_payroll_details.py`'s
  Associates-earnings parser: iterate every earnings-category line actually
  present in the `DepartmentTotals:002` block instead of searching for five
  fixed literal category names (`regular`, `overtime`, `holiday`, `sick`,
  `travel`); any category not in that known set now goes into a new
  `other`/`other_labels` bucket with a printed warning (same convention as
  the Associates-earnings parser's own unknown-category case), and
  `_build_journal()` adds it as its own labeled debit row rather than
  dropping it. **Testing**: no synthetic fixture exists for this format, so
  verified against both real client PDFs held for this reconciliation run —
  the check date 7/17/2026 (Run 0509) statement, which has a `Vacation
  40.00 $1,400.00` line that previously vanished silently, now shows
  "Admin other: $1,400.00 (Vacation)" and the journal entry is fully
  BALANCED ($19,706.55, previously OUT OF BALANCE by exactly $1,400.00);
  the check date 7/31/2026 (Run 0511) statement, which has no unrecognized
  categories, reproduces byte-identical output (BALANCED $28,556.09, no
  "Admin other" line). `pii_scan.py` clean. That 7/17/2026 statement can now
  be entered into QuickBooks.

- Literal single-space label gates across every bank parser — fixed
  2026-08-05. Follow-up to the `CitiVisaCostcoParser` balance-header fix
  (2026-07-30): `pdftotext -layout`'s column alignment can insert many
  spaces between words in a label (`"New    balance    $4,098.16"`), but
  most parsers assumed a literal single space, so the check silently missed
  the value instead of erroring. Added `contains_label(line, label)` to
  `parsers/base.py` (whitespace-tolerant substring check, `\s+` between
  each word of `label`) and routed all ~30 originally-logged sites through
  it across `amex.py`, `bofa.py`, `capital_one.py`, `chase.py`, `citi.py`,
  `northern_trust.py`, `usbank.py`, and `wells_fargo.py`; the two sites that
  were already regex-based (`capital_one.py`'s `\bNew Balance\b`,
  `usbank.py`'s `Beginning Balance on` pattern) got `\s+` widened directly
  instead.
  **A real gap in the original sweep, caught by testing rather than by
  inspection**: wrapping the boolean gate alone wasn't sufficient wherever
  a companion value-extraction regex on the same line *also* repeated the
  label text with its own literal space — e.g. `amex.py`'s `Closing Date`
  gate now matched a multi-spaced line correctly, but the following
  `re.search(r'Closing Date\s+(\d{2}/\d{2}/\d{2})', line)` still didn't,
  because "Closing" and "Date" themselves still had a literal single space
  between them. Caught immediately by the first new regression test
  (`AssertionError: None != '01/31/26'`) rather than shipping a fix that
  silently didn't fix anything. Audited every one of the ~30 sites for this
  same companion-regex pattern and widened each one found (`amex.py` x4,
  `bofa.py` x3 including `Statement Closing Date`, `wells_fargo.py` x3
  including `Statement Closing Date` and `Beginning/Ending balance on`,
  `northern_trust.py` x1 `Statement Period`, `usbank.py` x1 additional
  `Beginning Balance on` site not in the original list) — all found by
  reading the surrounding code at each site while fixing it, not by a
  fresh independent sweep, so this is not guaranteed exhaustive either (see
  the `bofa.py` "Payments and Other Credits" item logged separately above,
  found the same way but deliberately not folded into this fix).
  **Testing**: added one new synthetic test per affected parser class (9
  total, across `amex.py` x2, `bofa.py` x2, `chase.py`, `citi.py` x2,
  `northern_trust.py`, `wells_fargo.py` x2) with deliberately multi-spaced
  labels — the existing fixtures never varied spacing, so none of them
  would have caught this class of bug even with the helper in place, same
  lesson as the `tests/test_bofa_check_payees.py` rework. Full suite (353
  tests) and `pii_scan.py` both clean. `capital_one.py` and `usbank.py`
  have no synthetic coverage — `usbank_checking_duran` (the one real
  fixture reachable in this environment, cached locally) verified
  byte-identical via `tests/dump_report.py` before/after; `capital_one.py`
  has no fixture anywhere (real or synthetic — same absence noted in this
  file's "Architecture Proposal" section, where the Capital One migration
  itself is deferred for the identical reason), so verified instead via a
  standalone manual check (not committed as a test) confirming both the
  widened gate and regex produce identical, correct output against
  hand-built single-space and multi-space input. `smoke_all_fixtures.py`
  run against every real fixture in this environment: 23 passed, 4
  warnings (pre-existing, documented data issues unrelated to this change
  — the `citi_visa_costco_jojo`/`_2` unrecoverable-charge case and the BMO
  photo-fixture balance mismatches), 0 failed.

- `reconciliation_log.csv` historical gaps from the `mark_clean.py` upsert
  bug — data backfill completed 2026-08-04 (code root cause fixed
  2026-07-28, see `mark_clean.py`'s `update_csv()`; `Bookkeeping-clients`
  repo, not this one, since it's private client data). Re-auditing
  `recon_log.json` against `reconciliation_log.csv` on 2026-08-04 found the
  gap list had already shifted from the 18 pairs identified on 2026-07-28 —
  4 of the originally-cited examples (including `DE_ANZA... bmo_checking`)
  had since been backfilled naturally by ordinary reconciliation runs using
  the fixed `mark_clean.py`. Re-derived the list from current data instead
  of trusting the stale 2026-07-28 figure: **19 genuine `(client,
  account_type, statement_date)` gaps** remained across 6 clients (De Anza's
  4 BMO credit cardholders, Duran HCP, JoJo Hair Studio, MP Cheng, Needles
  Studio, Paintbox).
  Decision made 2026-08-04: backfill blank, not re-derive from statement
  PDFs — `recon_log.json` has `beginning_balance`/`ending_balance` for
  every gap but no `total_payments` field to source from, and re-deriving
  from the original PDFs for 19 historical statements was judged more work
  than the figures are worth recovering. Backfilled rows carry
  `source=backfill_2026-08-04` for traceability if the payments figures are
  ever recovered later. Committed directly to `reconciliation_log.csv` in
  `Bookkeeping-clients` (not via `write_both_logs()`, to avoid touching
  `recon_log.json`, which was already correct and is the source of truth
  this backfill was verified against). Hit a real merge conflict mid-backfill
  — another session had pushed 9 new rows to the same file in the time
  between the initial audit and the commit — resolved by rebasing and
  keeping both sides' additions (no overlapping keys, confirmed before
  resolving).

- `AmexStatementParser.parse()` double-counted a negative-amount line
  inside the Charges section — fixed 2026-07-14. The Payments & Credits
  pass scanned *all* of `lines` unconditionally, with no awareness of where
  the Charges section starts, so a genuine in-section credit adjustment
  (a negative `-$` amount, matched by `_credit_re` just as readily as any
  Payments-section line) got matched twice: once by the unscoped
  Payments/Credits pass, and again by the Charges pass. Fixed by computing
  `charges_start` once (moved earlier, shared by both passes) and bounding
  the Payments/Credits pass to `lines[:charges_start]`, falling back to the
  whole list if no `New Charges` header is found — the same tolerance the
  Charges pass already had for its own boundary. Found 2026-07-14 while
  migrating this parser to the Extract/Classify pipeline (constructing
  synthetic test coverage; none of the 4 real fixtures happen to contain a
  negative-amount line inside `New Charges`, so all 4 remain byte-identical
  after this fix). Updated
  `tests/test_amex_statement_synthetic.py::test_negative_amount_in_charges_section_routes_to_credit_not_charge`
  (now asserts exactly 1 match, not 2) and `test_bucket_counts_exhaustive`
  (credits 3, not 4). Per `CLAUDE.md`'s patch-fix log scan: `recon_log.json`'s
  11 `amex` entries all show `$0.00` difference, but that's not conclusive
  either way — the bug inflates `total_credits` and the `_add_missing_row()`
  padding symmetrically, so a balanced top-level difference doesn't rule
  out any of these having been affected. Flagged to the user, not corrected
  — resolving it would require re-parsing the historical statements, which
  the log alone can't support.

- `BankOfAmericaCreditCardParser.parse()` crashed on a real fee line —
  fixed 2026-07-14. `self.fees` was never initialized anywhere except
  inside the separate, conditionally-invoked `_try_recover_balance()`
  recovery path (only reached at `generate_report()` time, and only when
  the statement doesn't already tie out). Any real statement containing a
  `LATE PAYMENT FEE`, `RETURNED PAYMENT FEE`, or `ANNUAL FEE` line raised
  `AttributeError` the moment `parse()` reached it. Fixed by adding
  `self.fees = Decimal('0')` to `__init__`, matching every other attribute
  already initialized there. Found 2026-07-14 while migrating this parser
  to the Extract/Classify pipeline; confirmed dormant against both real
  fixtures (neither contains any of the three trigger phrases), so both
  remain byte-identical after this fix. Added a regression test
  (`tests/test_bofa_credit_synthetic.py::test_late_payment_fee_line_adds_to_fees_without_crashing`),
  since neither real fixture exercises this path. Per `CLAUDE.md`'s
  patch-fix log scan: `recon_log.json`'s 3 `bofa_credit` entries are all
  `CLEAN`/`DONE` with `$0.00` difference — consistent with the crash never
  having fired for these statements (a crash would prevent the run from
  completing at all, not produce a silently-wrong log entry), so nothing
  to correct there.

- `NorthernTrustCheckingParser` had zero CC-payment classification at all —
  fixed 2026-07-07. Added the same `_is_known_cc_network_payment()` +
  client `cc_keywords`/`cc_payment_vendors` fallback pattern used by every
  other checking parser (BofA/Amex/Wells Fargo/US Bank), splitting matched
  debits into a new `self.credit_card_payments` list (excluded from the
  generic debits bucket, matching every other parser's convention) and
  rendering them in their own "CREDIT CARD PAYMENTS" report section via the
  already-shared `_cc_payments_section()` helper. Also installed
  `pytesseract` in this sandbox (the `tesseract` binary was already
  present, just not its Python wrapper) — Northern Trust genuinely
  requires OCR with no pdftotext fallback, so this was previously
  completely untestable here; `tests/test_parsers.py`'s Northern Trust
  case now runs instead of skipping (158 → previously 157 passed/1
  skipped). Verified live against the one real Northern Trust fixture that
  exists anywhere (Golf Studio's, checked both the Drive test-fixtures
  folder and the real statement archive — nothing else exists): report is
  byte-identical except the timestamp, since that statement happens to
  contain zero CC-payment lines — confirms no regression but can't itself
  prove the new classification fires on real data. Added a synthetic test
  (`tests/test_cc_payment_classification.py::NorthernTrustCCClassificationTest`)
  reproducing the parser's real transaction-block text shape to prove the
  classification and section-separation actually work.

- `normalize_vendor()` was duplicated 5 ways — fixed 2026-07-07, a follow-up
  to the boilerplate survey. `parsers/base.py`'s `StatementParser` already
  had a base `normalize_vendor()`, but 4 subclasses (`usbank`, `northern_trust`,
  `bmo`'s two classes) each redefined an *upgraded* copy — identical to each
  other (confirmed via checksum) — adding a `.strip()` fallback the base
  lacked. A 5th (`WellsFargoCreditCardParser`) had a copy that was pure dead
  code, byte-identical to the base's un-upgraded version. Upgraded the base
  class to include the `.strip()` fallback and deleted all 5 duplicates.
  (`WellsFargoCheckingParser`'s separate override, which delegates to its
  own `_normalize()` for Wells-specific cleanup, is genuinely different and
  was left untouched.)
  Unlike the other boilerplate items, this changes the base class every
  parser inherits from — including ones with no override at all (BofA,
  Citi, Chase, Amex, Capital One), so it needed real verification, not just
  a mechanical-extraction argument. Traced where each of those parsers
  builds its vendor string before calling `normalize_vendor()`: BofA/Citi/
  Chase/Capital One already `.strip()` (and often whitespace-collapse) the
  description upstream, so the base's new fallback is a no-op there by
  construction; Amex was the one parser with an unstripped code path
  (`vendor_raw = txn_m.group(2)`, no `.strip()`), making it the only real
  behavior-change candidate. Verified via before/after diff against all 24
  real bank/credit-card fixtures (every parser type touched this session,
  excluding payroll) — zero real differences, only the `Generated:`
  timestamp line changed anywhere.
  Found one real test coupling while doing this:
  `tests/test_bmo_credit.py::test_normalize_vendor_with_config` monkeypatched
  `parsers.bmo._registry` to inject a test config, which worked while
  `normalize_vendor()` was defined directly in `bmo.py` (bare names resolve
  via the *defining* module, not the caller's). Once the method moved to
  `parsers/base.py`, the same monkeypatch silently stopped taking effect —
  not a bug in the centralization itself, but a real consequence of it.
  Fixed by also patching `parsers.base._registry` in the test.

- Three parser `__init__` methods bypassed `super().__init__()` entirely and
  silently reimplemented the base class's body inline — fixed 2026-07-07
  (item #4 from the boilerplate survey, flagged separately from items #1-3
  as "higher risk, worth doing deliberately" since it's an actual class-
  hierarchy inconsistency, not pure copy-paste):
  - `AmexStatementParser` needed a genuinely different fix, not just adding
    `super().__init__()`: it overrode a *differently-named* method
    (`_extract_text_amex()`) instead of the base class's `_extract_text()`,
    so calling `super().__init__()` naively would have run the base class's
    generic pdftotext extraction instead of Amex's zip-of-pages format.
    Renamed `_extract_text_amex` → `_extract_text` (no external references
    existed to the old name) so it properly overrides via normal
    polymorphism, then switched `__init__` to call `super().__init__()`.
  - `NorthernTrustCheckingParser` and `BMOCheckingParser` already had
    correctly-named `_extract_text()` overrides — Python's dynamic dispatch
    means `super().__init__()` already calls the *subclass's* version via
    `self._extract_text()`, so no rename was needed for these two, just the
    `super()` switch. Kept `self._ocr_text = None` set *before* the
    `super().__init__()` call in both, since `test_parsers.py` reads that
    attribute to distinguish "OCR unavailable" from a real parse failure,
    and the base `__init__` triggers `_extract_text()` immediately.
  - `BMOCreditCardParser` was deliberately left as-is — it has a genuine
    special case (`pdf_path=None` for the `load_from_dict()` manual-entry
    path) that the base `__init__` doesn't support at all; not a
    duplication bug, a real divergence in contract.
  Verified live against both real Amex fixtures (Charlie, Bravo) — reports
  byte-identical except the timestamp. Northern Trust and BMO have no
  OCR-capable fixture in this sandbox, so verified by direct construction
  instead: both classes still build correctly end-to-end (extra attributes
  present, `_ocr_text` still `None` when extraction can't run), confirmed
  identical to pre-fix behavior via `git stash` for both.

- General cross-parser boilerplate cleanup — fixed 2026-07-07, requested
  directly (centralize repeated logic into shared, generic functions rather
  than copy-pasted per-parser code):
  - `_now_pst()` was byte-for-byte identical (verified via checksum) and
    completely unused/dead code, copy-pasted into 8 parser files (bofa,
    wells_fargo, chase, citi, amex, northern_trust, usbank, bmo). Deleted
    all 8 local redefinitions — the real one already lives in `parsers/base.py`
    and is used correctly by `parsers/report.py`.
  - The OCR-availability import guard (`try: import fitz/pytesseract/PIL/io;
    OCR_AVAILABLE = True/False except ImportError: ...`) was copy-pasted
    into 7 files, but only `northern_trust.py` and `bmo.py` actually use
    fitz/pytesseract/Image anywhere — wells_fargo/usbank/chase/citi/amex had
    zero calls to any of it (confirmed `OCR_AVAILABLE` itself was never even
    read in those 5). Deleted the dead copies outright; added
    `parsers/ocr_support.py` as the one shared definition, imported by the
    two files that actually need it.
  - The balance-tolerance check (`ok = abs(calc - actual) < Decimal('0.01')`)
    was copy-pasted at 13 call sites across 9 files, including the magic
    number itself. Added `_is_balanced(calc, actual, tolerance=Decimal('0.01'))`
    to `parsers/report.py`, with `tolerance` as an explicit parameter — BMO
    uses a deliberately looser `0.05` (real, intentional difference, not a
    typo), preserved via `_is_balanced(calc, actual, tolerance=Decimal('0.05'))`
    at its two call sites rather than silently tightened to the default.
  While doing this, found and fixed two unrelated, pre-existing, real bugs
  in the same files (not something this cleanup set out to find, but
  surfaced by touching these exact import lines):
  - `parsers/northern_trust.py` and `parsers/bmo.py` both did `from
    parsers.report import *`, but Python's `import *` excludes names
    starting with underscore unless the source module defines `__all__`
    (`parsers/report.py` doesn't). Every report-section helper
    (`_report_header`, `_balance_check`, `_deposits_section`, etc.) is
    underscore-prefixed, so both modules had **none of them** — a
    `NameError` on the very first line of `generate_report()` that would
    fire on any real machine where these parsers' PDF/OCR extraction
    actually succeeds. Never caught before: Northern Trust needs OCR, which
    isn't available in this sandbox (so `generate_report()` is never
    reached here at all), and nobody had exercised BMO's checking report
    far enough to hit the specific missing calls
    (`_deposits_section`/`_adp_section`/`_checks_section`/`_individual_section`).
    Confirmed via `git stash` that this is a real, reproducible crash
    against the pre-fix code (`NameError: name '_report_header' is not
    defined`), not theoretical. Fixed both by adding explicit imports for
    the specific underscore-prefixed helpers each file actually calls,
    matching the pattern every other parser already uses.
  - Added `tests/test_report_helper_imports.py`: statically parses every
    parser file's call sites against `parsers.report`'s real helper names
    (excluding any name the file defines locally, e.g. a nested function
    that deliberately shadows a module-level helper of the same name — Wells
    Fargo does this for `_individual_section`, which is correct as-is) and
    asserts the module actually resolves each one it calls. Confirmed via
    `git stash` that this test fails against both pre-fix files and passes
    post-fix — this is now a general regression guard against the same
    `import *` gap recurring in any parser, not just the two found live.
  Verified via before/after diff against all 14 real fixtures this session
  has touched (BofA, Amex, Chase, Citi, US Bank, Wells Fargo) — every report
  is byte-identical except the `Generated:` timestamp line. Northern Trust
  and BMO can't be exercised against real fixtures in this sandbox (OCR
  unavailable), so verified synthetically instead: constructed minimal
  parser instances directly and confirmed `generate_report()` now completes
  without error and both PASSED/FAILED balance-check paths render correctly,
  including BMO's `0.05` tolerance specifically (a diff of `0.03` passes,
  matching its looser tolerance; a diff of `0.10` correctly fails).

- Extended the BofA `credit_card_payments` fix (below) to Wells Fargo and US
  Bank checking parsers — fixed 2026-07-07. Both had the same root cause
  (a CC-payment list computed but never exposed as `self.credit_card_payments`,
  so `reconcile_comprehensive.py`'s unrecognized-payment flag could never
  fire), plus their own narrower classification gaps on top:
  - `WellsFargoCheckingParser` only matched two hardcoded literal patterns
    (`'WFB Credit Card'`, `'Online Transfer to'`) — no generic fallback and
    no per-client `cc_keywords`. Widened to also check
    `_is_known_cc_network_payment()` and the client's `cc_keywords` config,
    matching BofA/Amex.
  - `USBankCheckingParser` had **zero** generic fallback at all — only a
    client's own manually-curated `cc_payment_vendors` list matched, so a
    bare "AMERICAN EXPRESS"/"CAPITAL ONE" payment for any client without
    that config populated would silently land in generic Withdrawals.
    Added `_is_known_cc_network_payment()` as an additional fallback
    alongside the existing `cc_payment_vendors` config (kept, not renamed —
    backward compatible with clients already using it, e.g. Bravo HCP).
  Verified live: Bravo HCP's real `usbank_checking` fixture now correctly
  flags `⚠ Unrecognized Amex payment $2,000.00 on 04/03/26 — no Amex
  statement on file (ASK CLIENT) — Not Recognized Account`, where it
  silently never had before. Confirmed zero regression via before/after
  diff against both real fixtures (Golf Studio's `wells_fargo_checking`,
  Bravo HCP's `usbank_checking`) — Wells Fargo's report is byte-identical
  (no bare-network debit in that particular statement to reclassify); US
  Bank's diff shows only the new flag line, nothing else changed. Northern
  Trust has no CC-payment classification logic at all yet (separate, larger
  gap, noted as a new open item above). 6 new tests in
  `tests/test_cc_payment_classification.py` cover both parsers.

- Product decision made 2026-07-07 on the "checking account regularly pays a
  card-network bill with no corresponding reconciled account" item below:
  decided NOT to add a new tracked account for the client involved (Foxtrot
  Hair Studio's recurring $3,900/mo Amex bill payment from `bofa_checking`)
  — instead, strengthen the existing unrecognized-payment flag so it keeps
  catching this every month without needing a full Amex statement/account
  setup. While implementing that, found the flag mechanism had a real gap:
  `reconcile_comprehensive.py`'s "flag unrecognized CC payments" check reads
  `getattr(parser, 'credit_card_payments', [])`, but `CitiCheckingParser` was
  the *only* parser that ever set `self.credit_card_payments` — BofA's
  checking parser computed the equivalent list purely as a local variable
  inside `aggregate_transactions()`, returned but never assigned to `self`.
  This meant the flag could never have fired for the exact Foxtrot case
  that prompted this item — that `recon_log.json` entry was added manually
  by a human noticing it by eye, not by the automated check. Fixed in
  `parsers/bofa.py`: `aggregate_transactions()` now also sets
  `self.credit_card_payments` (both `BankOfAmericaCheckingParser` and
  `BankOfAmericaSavingsParser`, which inherits the same method). Also added
  `abs()` before formatting the payment amount in the flag message
  (`reconcile_comprehensive.py`) — BofA stores checking debits as negative,
  Citi as positive, and the message only needs the magnitude. Also appended
  "— Not Recognized Account" to both the Amex and Chase flag messages, per
  explicit request, so these are easy to spot/filter in `recon_log.json`
  going forward. Verified live against the real Foxtrot `bofa_checking`
  statement (`FOXTROT HAIR STUDIO LLC_bofa_checking_2026-06-30.pdf`): the
  flag now correctly fires — `⚠ Unrecognized Amex payment $3,900.00 on
  06/29/26 — no Amex statement on file (ASK CLIENT) — Not Recognized
  Account` — where it silently never had before. Confirmed no regression
  against other real BofA checking/savings fixtures (Echo, Foxtrot
  savings) — balances and reports unchanged. Wells Fargo/US Bank/Northern
  Trust have the same underlying gap, noted as a new open item above (out
  of scope here — today's incident was specifically a BofA case).
  `tests/test_cc_payment_classification.py::test_credit_card_payments_exposed_on_self`
  covers the regression.

- `payroll_clients/adp_payroll_details.py`'s Associates (dept 002) earnings
  regex (`_ASSOC_EARNINGS_LINE_RE`) was end-anchored (required the line to
  end right after the dollar amount) — introduced 2026-07-06 while fixing
  the "Sick" category drop, and merged without catching this because the
  fix's own regression test used clean, hand-built text lines. Found
  2026-07-07 running `payroll.py` end-to-end against real Drive fixtures
  (Echo Hair Studio's 6/15/2026 and 6/30/2026 payroll PDFs, pulled fresh
  from Drive — not the older cached test fixture): pdfplumber flattens
  ADP's multi-column table into one text line per row, so a real earnings
  line has tax/deduction columns trailing on the same line (e.g. `"Regular
  130.43 $2,382.75 FEDFIT $435.38 ..."`), which an end-anchored regex never
  matches. Every Associates category came back $0, understating real
  payroll by $4,753.23 and $1,556.37 on the two runs (all of it silently
  misattributed to "out of balance" rather than a parsing failure). No
  historical `payroll_log.csv` entries existed yet for either check date,
  so no backfill was needed. Fixed by dropping the end anchor (matching
  how `_ASSOC_TIPS_RE` already worked, and how the pre-2026-07-06 code
  worked via unanchored `re.match`). Verified both real fixtures now
  balance exactly; added a regression test reproducing the real
  trailing-column line shape (`test_real_shaped_lines_with_trailing_tax_columns_still_match`).

- Two bugs found via a full regression sweep — downloaded and ran
  `reconcile_comprehensive.py --dry-run` against all 17 real bank-statement
  fixtures in the Drive test-fixtures folder (not just the 1-2 pulled per
  fix earlier), confirming nothing else broke and surfacing these two
  pre-existing issues, both fixed 2026-07-07:
  - `parsers/citi.py` stored transaction amounts as `str(amount)` instead
    of `Decimal` in four places (`CitiCheckingParser.adp_transactions`,
    `.credit_card_payments`, `.charges` in `parse()`, and
    `CitiVisaCostcoParser.charges` in both `parse()` and
    `load_from_dict()`) — inconsistent with sibling fields in the very same
    functions (`self.checks`/`self.credits`), which already stored
    `Decimal` directly. This crashed `reconcile_comprehensive.py`'s "flag
    unrecognized CC payments" check on every real Citi checking/savings
    statement with an autopay/credit-card-payment line
    (`f"${pmt['amount']:,.2f}"` raises `Unknown format code 'f' for object
    of type 'str'` on a `str`), silently swallowing the intended "ASK
    CLIENT" flag every time (caught by a broad `except`, printed as "CC
    flag check failed"). Fixed at the source in `citi.py` (drop the
    unnecessary `str()` casts) and defensively in
    `reconcile_comprehensive.py` (normalize with `Decimal(str(...))` before
    formatting, so the shared flag-check code can't crash regardless of
    which parser's data feeds it). Verified live against the real Citi
    checking/savings fixtures: the flag now correctly fires
    (`⚠ Unrecognized Chase payment $1,902.85 on 05/05/26 — no Chase
    statement on file (ASK CLIENT)`) instead of crashing.
  - `ChaseParser.generate_report()` (`parsers/chase.py`) imported
    `_balance_check` but never called it — unlike every other credit-card
    parser (BofA, Amex, Wells Fargo, Citi, Capital One), Chase
    Ink/Sapphire/United statements never printed an explicit "Balance
    verification: PASSED/FAILED" line at all. The underlying numbers
    already tied out correctly (verified against a real Chase Ink
    statement); this was a missing confirmation step, not a silent
    miscalculation. Added the same `calc`/`_balance_check()` pattern used
    by the other parsers.
  - `tests/test_citi_amount_types.py` (5 tests) and
    `tests/test_chase_balance_check.py` (2 tests) cover both regressions;
    confirmed both fail against pre-fix code.
- `adp_payroll_details.py`'s Associates (dept 002) earnings-category list
  was a hardcoded allowlist with no fallback — fixed 2026-07-07.
  `parse_payroll_details()` only summed labels it explicitly regex-matched
  (`Regular`, `Overtime`, `RestTime`, `Commission`, `Sick`), so any other
  ADP earnings category (`Holiday`, `Bonus`, `Vacation`, etc.) would
  silently vanish from `assoc_gross` the same way `Sick` did until
  2026-07-02 (a client's run came up $143.60 out of balance). Extracted the
  block into its own `parse_associates_earnings()` function and replaced
  the allowlist with a generic "Label &lt;hours&gt; $&lt;amount&gt;" line
  matcher: known labels still populate their own field, but an
  unrecognized label is now summed into `assoc["other"]` (still included in
  `assoc_gross`) with a printed note, instead of silently dropping out —
  "included but unlabeled" rather than "silently missing," per the
  root-cause fix this item called for. Tips
  (`QualifiedTipPaid*`/`NonqualifiedCredit`) stay deliberately excluded
  from the generic sum, unchanged from before — they're tracked separately
  via `totals["all_tips"]` into their own pair of journal rows. No real
  fixture exists locally for this format (`echo_hair_studio.json` has no
  `payroll_format` set, and its manifest-listed fixture PDF isn't present
  in this checkout), so `tests/test_adp_payroll_details_earnings.py`
  verifies the extracted function directly against hand-built text
  matching the existing regexes' exact shape — 6 tests covering the known-
  category regression, an unrecognized category being included instead of
  dropped, multiple unrecognized categories, tips exclusion, and boundary
  handling.
- Check-image payee extraction was entirely manual — fixed 2026-07-07,
  **scoped to BofA checking only** (the only checking parser with any
  check-image mechanism at all; Wells Fargo/Citi/US Bank/Northern Trust
  collect no check-image data and are out of scope until a real fixture
  exists for one of them). Added `extractors/vision_helper.extract_check_payees()`
  — a Claude Vision call reusing the module's existing balance-recovery
  plumbing (`is_available()`, batching, code-fence stripping) with its own
  narrower prompt/response shape (a plain payee list, not the balance JSON).
  Wired into `BankOfAmericaCheckingParser.extract_check_payees()` as an
  **opt-in** path (`BOOKKEEPING_VISION_CHECK_PAYEES=1` — off by default,
  since it's a real per-statement Anthropic API cost); falls back to the
  existing pytesseract path on any failure or when the gate is off, so
  default behavior is byte-for-byte unchanged (verified against a real
  fixture: identical report output with the gate off).
  Also fixed a related gating bug found while live-testing this: the whole
  check-image mechanism (both old and new) was gated behind a single
  `OCR_AVAILABLE` flag requiring `fitz` **and** `pytesseract` **and**
  `PIL` — meaning Vision, which only needs `fitz`/`PIL`, was needlessly
  blocked in any environment missing `pytesseract` specifically. Split into
  `_CHECK_IMAGE_LIBS_AVAILABLE` (fitz+PIL, gates the whole function) and
  `OCR_AVAILABLE` (adds pytesseract, gates only the OCR fallback loop
  specifically).
  Live-tested against a real fixture with an actual "Check images" page:
  confirmed the gate opens, images convert correctly, and a genuine
  Anthropic API call is attempted and its result plumbed back to the right
  check — but couldn't confirm a *successful* real extraction, since this
  sandboxed environment's `ANTHROPIC_API_KEY` returns `401 invalid x-api-key`
  for direct SDK calls outside the Claude Code harness itself; the observed
  failure-and-fallback behavior (clear diagnostic printed, graceful
  degradation to blank payee since pytesseract also isn't installed here)
  matched the designed error-handling contract exactly. 16 new tests across
  `tests/test_vision_helper_check_payees.py` (the extraction function in
  isolation) and `tests/test_bofa_check_payees.py` (gate on/off, success,
  and Vision-failure-falls-back-to-OCR) cover the mocked contract.
- `CitiVisaCostcoParser`'s closing-date regex wasn't OCR-noise-tolerant —
  fixed 2026-07-06. Confirmed against a real scanned Citi Costco fixture
  that this was a live bug, not just a latent risk: the billing-period text
  OCR'd to `"Billing Period: O3/2O//6-O4/2dt26"` (a dropped digit and stray
  letters, not just simple O/l digit confusion) — completely unrecoverable
  even after adding OCR-digit tolerance to the primary regex. Added a
  fallback: the same closing date OCR'd cleanly a few lines later as
  `"$209.49 as of 04/20/26"` (from "New balance as of \<date\>"), so
  `_extract_closing_date()` now tries that when the billing-period pattern
  fails. Also made the primary pattern search the whole statement with
  whitespace collapsed (not line-by-line), since OCR can split "Billing
  Period" and its dates across a line break. Verified live: the real
  fixture now reports `Statement Period: 04/20/26` in the reconciliation
  report; full before/after report diff shows only that one line added, no
  other changes. `tests/test_citi_costco_closing_date.py` covers the clean
  regression case, whitespace/line-split noise, mild digit confusion, the
  real severely-garbled fixture text (verbatim), and the "neither pattern
  matches" case.
- `test_payroll_end_to_end.py` didn't cover `adp_payroll_departments`/
  `adp_labor_distribution` — fixed 2026-07-06. Neither format has a separate
  `_build_journal()` to call directly like the other four (their rows are
  built inline in `run_adp_payroll_departments()`/`run_adp_labor_distribution()`),
  so reimplementing that logic in the test would have duplicated it. Instead
  added runners that call the real functions with `_qb_confirm`/
  `append_payroll_log`/`append_digest_log`/`archive_payroll_pdf`/
  `load_config` monkeypatched to capture args instead of prompting/writing/
  uploading, per the root-cause fix this item called for.
  `adp_labor_distribution` logs Agency (Div 50) and Admin (Div 10) as two
  separate `payroll_log.csv` rows, so it gets two manifest entries
  (`adp_labor_distribution_agency`/`_admin`) pointing at the same PDF,
  matching production's real two-log-writes-per-run shape. No real fixtures
  for either format are available in this environment (the ones the
  original item cited aren't present in the local private-clients
  checkout), so `tests/test_adp_multi_journal_wiring.py` proves the wiring
  itself with hand-built synthetic ADP report text verified against the
  real parsing functions — runs anywhere, including CI, independent of
  fixture availability.

  **Update 2026-07-07:** real fixtures for both formats are now committed
  to `Bookkeeping-clients/fixtures/` (`fixture_adp_payroll_detail_acme.pdf`
  + `fixture_adp_payroll_liability_acme.pdf` for Acme Appliance;
  `fixture_adp_labor_distribution_bravo.pdf` for Bravo HCP) and wired into
  the local, gitignored `tests/payroll_fixtures_manifest.json`. The
  synthetic-only limitation above no longer applies —
  `test_payroll_end_to_end.py` now runs all three against real data:
  `adp_payroll_departments_sample` (Acme Appliance, 14-row journal, BALANCED
  $26,691.94), `adp_labor_distribution_agency_sample` (Bravo Div 50,
  BALANCED $30,274.20), `adp_labor_distribution_admin_sample` (Bravo Div
  10, BALANCED $4,140.38) — 7/7 payroll fixtures passing, 0 skipped.
- `cc_keywords` was a manually-maintained per-client list with no fallback —
  fixed 2026-07-06. `parsers/bofa.py` and `parsers/amex.py`'s
  `AmexCheckingParser` each hand-rolled their own partial, mutually
  inconsistent inline pattern list (`'CITI CARD'`/`'CREDIT CARD'`/`'CITICTP'`
  in one; `'AMEX EPAYMENT'`/`'CHASE CREDIT CRD'`/`'CREDIT CARD'`/`'AUTOPAY'`
  in the other) for recognizing a checking-account debit as a credit card
  payment before falling back to a client's own `cc_keywords`. Neither
  included bare major network names — exactly the gap that let the real
  ~$3,900/mo Amex bill payment (2026-07-02) land in generic "Withdrawals and
  Debits". Consolidated into one shared `_KNOWN_CC_NETWORK_PATTERNS` list +
  `_is_known_cc_network_payment()` helper in `parsers/base.py`, now including
  `AMERICAN EXPRESS`, `CAPITAL ONE`, `DISCOVER CARD`, `BANK OF AMERICA CREDIT
  CARD`, `WELLS FARGO CARD`, and `BMO CREDIT CARD` as bare fallback matches.
  Wells Fargo/Citi/US Bank/Northern Trust checking parsers still have no
  `cc_keywords`/CC-payment classification at all — out of scope here, noted
  for a future pass. Verified live against a real BofA checking fixture:
  full before/after report diff is byte-identical (this client's existing
  transactions already matched the old generic `'CREDIT CARD'` substring, so
  the fix is purely additive — zero regression risk demonstrated on real
  production data). `tests/test_cc_payment_classification.py` covers the
  previously-supported patterns (regression), the newly-added networks, and
  confirms unrelated vendors aren't misclassified.
- `drive_archiver.py`'s `_get_service()` never actually used service-account
  credentials — fixed 2026-07-06. Found while browsing Drive fixtures: after
  successfully building `service_account.Credentials` from
  `GOOGLE_SHEETS_CREDENTIALS`/`sheets_credentials.json` (source 3), the next
  guard was `if not creds or not creds.valid`. A freshly-constructed service-
  account credential always reports `valid=False` until its first actual API
  request (google-auth fetches the token lazily), so this always fell
  through to source 4 (interactive OAuth), found no `drive_credentials.json`,
  and raised `"No Drive credentials found"` — even with perfectly good
  credentials already built. Effectively dead code for anyone relying on
  service-account auth without a `DRIVE_TOKEN_B64`/`drive_token.pickle`
  already set up. Fixed by changing that guard to `if not creds:` — by that
  point in the function, a non-`None` `creds` always means an earlier source
  already succeeded (OAuth expiry/refresh is handled separately, earlier, for
  sources 1/2). Confirmed live against the real Drive fixtures folder (listed
  real files via the service-account path with no token pickle present), and
  added `tests/test_drive_archiver_credentials.py` (mocks
  `from_service_account_info`/`build`, no real credentials or network
  needed) — reproduces the original `OSError` against pre-fix code via
  `git stash`, passes against the fix.
- Vendor-normalization tests (`tests/test_aggregations.py`,
  `tests/test_vendor_normalize.py`) failed non-deterministically depending on
  the machine running them — fixed 2026-07-06. Actual root cause was
  narrower than originally suspected: it wasn't test run order or cross-test
  mutation — `parsers.base._registry` is a module-level singleton built once
  from `log_utils.get_clients_dir()`, which prefers a private clients
  directory (`BOOKKEEPING_CLIENTS_DIR`/`~/.bookkeeping/clients`) over the
  repo-local `clients/` fallback whenever one exists. On any real
  bookkeeper's machine that private directory always exists, so the
  singleton never sees `clients/example_client.json`'s "ACME INC" at all —
  `AmexAggregation`/`BofaCheckingAggregation`/`ClientRules` deterministically
  failed there (confirmed reproducible even running each file alone), while
  passing on a fresh checkout with no private clients dir. Fixed by adding
  `tests/_registry_test_utils.py` (`install_example_registry()`/
  `restore_registry()`) — the 3 affected test classes now pin
  `parsers.base._registry` to a `ClientRegistry` scoped to the repo's own
  `clients/` dir in `setUp`/`tearDown`, instead of depending on the
  environment-dependent singleton. `test_vendor_normalize.py` also needed its
  `from parsers.base import _registry` import changed to `import parsers.base
  as base_mod` — the old static import bound the name once at module load,
  so reassigning `parsers.base._registry` in `setUp` wouldn't have been
  visible to it. Full suite now passes 69/69 (10 skipped for missing private
  fixtures), verified order-independent and repeatable across multiple runs.
- Every payroll client now has `payroll_key`/`payroll_format` set — fixed
  2026-07-02. `charlie_academy` → `adp_payroll_1099` and `hotel_dental` →
  `adp_payroll_professional` verified by running the real fixtures
  (`fixture_adp_payroll_detail_charlie.pdf`, `fixture_adp_payroll_detail.pdf`)
  through the parser and confirming a balanced journal entry.
  `foxtrot_hair_studio` → `adp_payroll_tipped` verified by confirming every
  config field `adp_payroll_tipped.py` reads (`workers_comp_credit`,
  `contractor_display_name`, `departments`, etc.) was already present in
  `foxtrot_hair_studio.json` — clearly written for that runner, no fixture
  needed. All three also match the legacy format-name-as-client-key mapping
  in `Bookkeeping-clients/repair_logs.py`'s `CLIENT_KEY_MAP`, an independent
  corroborating signal.

- `mark_clean.py`'s `find_pending()` required an exact match against the full
  tracker key (e.g. `ACME_SALON_LLC`) — fixed 2026-07-02. Several client keys
  documented in `Bookkeeping-clients/CLAUDE.md`'s client table drop the legal
  suffix the tracker key keeps, so `mark_clean.py` reported "no entry found"
  while listing the exact matching entry in the same error output. Now
  accepts the tracker key or an underscore-boundary prefix of it.

- `WellsFargoCheckingParser` and `NorthernTrustCheckingParser` never set
  `closing_date`/`statement_date` — fixed 2026-07-02, same bug/fix pattern as
  `parsers/bofa.py`. Found (along with the still-open BMO and Citi Costco
  issues above) by wiring `tests/fixtures_manifest.json` to `source: "repo"`
  entries pointing at real fixtures already in `Bookkeeping-clients/fixtures/`
  so `test_parsers.py` could actually run instead of skipping for lack of
  Drive credentials. Verified via `pytest tests/test_parsers.py` against real
  fixtures, not just direct parser calls.
- Payroll runs entered in QuickBooks outside a session got re-derived next
  time — fixed 2026-07-06: added `mark_payroll_done.py <client_key>
  <check_date> <bank_credit>`, parallel to `mark_clean.py` for reconciliation.
  Writes `payroll_log.csv`, `reconciliation_log.csv`, and `recon_log.json`
  straight from the check date and known bank-credit total, without
  reparsing the ADP PDFs. `client_key` accepts either a client's
  `payroll_key` or its name/canonical key/alias — all resolve through
  `ClientRegistry`'s alias map, which already registers `payroll_key`
  (fixed separately in `34262e7`). `payroll_log.csv` marks the `balanced`
  column `"N/A (marked done — not parsed from PDFs)"` since
  there's no journal-entry breakdown to cross-check without the PDFs.
  Covered by `tests/test_mark_payroll_done.py` (temp clients/logs dirs, git
  push monkeypatched out — no real client data touched). The underlying
  asymmetry (reconciliation always logs an `IN_PROGRESS` entry on parse;
  payroll logs nothing until confirmed) is unchanged — this only adds the
  retroactive escape hatch the roadmap called for.
- Schema `statement_types` enum drift blocking all clients on startup — fixed
  2026-07-06: a single client config with an unrecognized `statement_type`
  (e.g. a new parser subtype not yet added to the `clients/_schema.json`
  enum) caused `ClientRegistry._load()` to raise and abort construction
  entirely, so *no* clients loaded even though only one config was bad.
  `parsers/base.py` now warns to stderr and skips just the offending config,
  same as the existing non-dict-JSON skip path; every other client still
  loads. The enum itself is unchanged (still catches genuine typos —
  `tests/test_config_and_logs.py::test_registry_rejects_invalid_config`
  updated to assert isolation instead of a raised `ValueError`) — a brand
  new parser subtype still needs the manual enum update to be recognized,
  it just no longer takes the whole registry down in the meantime.
- Pay-by-Pay (workers comp) silently dropped from payroll JE — fixed 2026-06-24:
  `adp_payroll_departments` now extracts `DebitforPay-by-Pay` from Liability PDF in
  `parse_cash_splits()`; all three formats (`departments`, `professional`, `1099`) emit
  debit+credit rows using `workers_comp_account`/`pay_by_pay_account` config key and
  print a JE balance cross-check. Code supports both key names; rename `pay_by_pay_account`
  → `workers_comp_account` in client configs when convenient.
- Ghost row in `reconciliation_log.csv` for a Citi Costco May 2026 entry (`total_payments = 0.00`,
  no `account_ending`) — confirmed absent from Bookkeeping-clients on 2026-06-24; row was
  never written to the canonical copy, so no deletion needed.
- `citi_visa_costco → citi_costco` alias missing from `load_reconciliation_log`
  in `send_morning_digest.py` — fixed 2026-06-22 by reading `acct_type_map`
  from `sheets_config.json` instead of a hardcoded dict.
- `repository_dispatch` in `reconcile_comprehensive.py` pointed at old repo
  `sarah-levine/Bookkeeping` — fixed 2026-06-22 to use `Bookkeeping-clients/dispatches`
  with `event_type: logs-updated`.
- `manual_statement_entry.py` had no sheet sync dispatch — fixed 2026-06-22.
- `CitiVisaCostcoParser.generate_report()` not passing `statement_date` to
  `_report_header` in the `load_from_dict` path — fixed 2026-06-22.
- `citi_visa_costco` not supported in `manual_statement_entry.py` — fixed
  2026-06-22 by adding `load_from_dict` to `CitiVisaCostcoParser` and wiring
  the type into `PARSER_BY_TYPE`.
- `write_both_logs` upsert key only matched `(client, account_type)` — fixed
  2026-06-24 by adding `statement_date` to the key, matching `upsert_recon_log`.
- `manual_statement_entry.py` never wrote to logs — fixed 2026-06-24 by calling
  `write_both_logs` after `generate_report()`; also added `bmo_credit` to
  `PARSER_BY_TYPE`.
- No BMO credit card parser — fixed 2026-06-24 by adding `BMOCreditCardParser`
  to `parsers/bmo.py` with `load_from_dict()`, `parse()`, `generate_report()`,
  and `_expand_date()` (MM/DD/YYYY normalization); wired `bmo_credit` into
  `detect_statement_type()`, `STATEMENT_TYPE_LABELS`, and the parser dispatch in
  `reconcile_comprehensive.py`. Pure-Python PDF text extraction and OCR fallback
  (pdftoppm + tesseract) added in `parsers/pdf_utils.py`.
- `detect_statement_type()` OCR fallback missing `bmo_credit` branch — fixed
  2026-06-24 by adding a `bmo_credit` check before `bmo_checking` in the OCR
  fallback block, keying on `BUSINESS PLATINUM`/`PLATINUM REWARDS`/`REWARDS
  CREDIT CARD`/`INDIVIDUAL BILL ACCOUNT` with guards against checking keywords.
- `BMOCreditCardParser._extract_text()` timed out on scanned PDFs — fixed
  2026-06-24 by replacing the bare pdftotext-only fallback with the same
  PyMuPDF + pytesseract pattern used by `BMOCheckingParser`.
