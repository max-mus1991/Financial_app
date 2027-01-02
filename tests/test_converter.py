"""Smoke tests for pdf2firefly — run: python tests/test_converter.py

Full-statement tests run automatically when the two real Capital One
statements are present; regex + rule tests always run.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pdf2firefly as p  # noqa: E402

FAILS = 0

def check(name, cond):
    global FAILS
    print(f"  {'ok' if cond else 'FAIL':<4} {name}")
    if not cond:
        FAILS += 1


# --- regex fixtures taken verbatim from real statements -------------------
LINES = [
    ("spend",    "Oct 13 Oct 13 CAPITAL ONE AUTOPAY PYMT - $181.00", "payment"),
    ("spend",    "Sep 30 Oct 1 SQ *THE MOVING GENERAL Brooksville FL $653.25", "spend"),
    ("spend",    "Aug 28 Aug 29 Prime Video Channels SEATTLE WA $13.99", "spend"),
    ("spend",    "Sep 10 Sep 11 FSI*CONED BILL PAYMENT NEW YORK NY $247.28", "spend"),
    ("spend",    "Sep 21 Sep 21 CAPITAL ONE AUTOPAY PYMT - $46.00", "payment"),
    ("fee-bare", "Interest Charge on Purchases $145.66", "fee"),
    ("zero",     "Interest Charge on Cash Advances $0.00", "skip"),
]

print("line patterns:")
for kind, line, want in LINES:
    m = p.CAP_ROW.match(line)
    if kind == "fee-bare":
        m2 = p.BARE_ROW.match(line)
        ok = bool(m2) and float(m2.group(3)) == float(line.split("$")[-1])
    elif kind == "zero":
        m2 = p.BARE_ROW.match(line)
        ok = bool(m2) and float(m2.group(3).replace(",", "")) == 0.0
    else:
        ok = bool(m) and (
            (want == "payment") == bool(p.PAYMENT_START.match(m.group(3).upper()) or m.group(4))
        )
    check(f"{line[:44]!r} -> {want}", ok)

# CONED BILL PAYMENT must NOT be a payment (regression)
m = p.CAP_ROW.match("Sep 10 Sep 11 FSI*CONED BILL PAYMENT NEW YORK NY $247.28")
check("CONED BILL PAYMENT classified as spend",
      m and not p.PAYMENT_START.match(m.group(3).upper()) and not m.group(4))

# --- rules ---------------------------------------------------------------
rules, default = p.load_rules(Path(__file__).resolve().parent.parent / "rules.json")
def cat(desc, kind="spend"):
    return p.categorize(p.Txn("2026-01-01", desc, 1.0, kind), rules, default)

print("rules:")
check("MOVING GENERAL -> Dining",   cat("SQ *THE MOVING GENERAL Brooksville FL") == "Dining")
check("MCDONALD -> Fast Food",      cat("MCDONALDS #4521") == "Fast Food")
check("AMAZON MKTPL -> Shopping",   cat("AMAZON MKTPL*539XL6LP2") == "Shopping")
check("ConEd -> Bills",             cat("FSI*CONED BILL PAYMENT NEW YORK NY") == "Bills")
check("Xbox -> Subscriptions",      cat("Microsoft*Xbox Game Pa Redmond WA") == "Subscriptions")
check("unknown -> Uncategorized",  cat("TOTAL MYSTERY MERCHANT") == "Uncategorized")
check("payments auto -> Payments", cat("CAPITAL ONE AUTOPAY PYMT", "payment") == "Payments")
check("fees auto -> Fees",         cat("Interest Charge on Purchases", "fee") == "Fees")

# --- full parse against real statements if present ------------------------
PDFS = [
    ("/app/data/uploads/2026/12/30/b70d869cd4b34fbf9710e23afeb82609.pdf",
     {"spend": 1306.50, "payment": 181.00, "fee": 145.66}),
    ("/app/data/uploads/2026/10/19/25f55af3b35743799a9a9203cfb21e4b.pdf",
     {"spend": 825.79, "payment": 46.00, "fee": 44.02}),
]
for path, expect in PDFS:
    if not Path(path).is_file():
        print(f"skip full-parse (not present): {path}")
        continue
    txns, acct = p.parse_pdf(Path(path), None)
    got = {k: round(sum(t.amount for t in txns if t.kind == k), 2)
           for k in ("spend", "payment", "fee")}
    check(f"{Path(path).name}: totals {got} == {expect}", got == expect)
    if "7003" in path:
        check("Oct 7003: Sep 30 charge resolved to 2026-09-30",
              any(t.date == "2026-09-30" for t in txns))
        check("Oct 7003: account detected 'Capital One 7003'", acct == "Capital One 7003")

print(f"\n{'ALL TESTS PASSED' if FAILS == 0 else f'{FAILS} FAILURES'}")
sys.exit(1 if FAILS else 0)
