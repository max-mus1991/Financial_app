#!/usr/bin/env python3
"""
pdf2firefly.py — convert PDF bank / credit-card statements into Firefly III import CSVs.

Tuned for Capital One card statements (verified on real Quicksilver / QuicksilverOne
statements); generic fallback line pattern for other banks.
Auto-categorizes merchants via rules.json (add your own with --add-rule).

Usage:
  python pdf2firefly.py statement.pdf
  python pdf2firefly.py *.pdf --account "Capital One 7003"
  python pdf2firefly.py statement.pdf --dry-run          # preview rows, no CSV
  python pdf2firefly.py --add-rule "MCDONALD=Fast Food"  # save a new rule and exit
  python pdf2firefly.py statement.pdf --out-dir ./out

Dependency:
  pip install pdfplumber
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

try:
    import pdfplumber
except ImportError:
    sys.exit("Missing dependency — run:  pip install pdfplumber")

# --------------------------------------------------------------------- patterns
MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
AMT = r"\$\s?(\d[\d,]*\.\d{2})"

# Capital One transaction line (verified on real statements):
#   "Oct 13 Oct 13 CAPITAL ONE AUTOPAY PYMT - $181.00"
#   "Sep 30 Oct 1 SQ *THE MOVING GENERAL Brooksville FL $653.25"
#   "Aug 28 Aug 29 Prime Video Channels SEATTLE WA $13.99"
CAP_ROW = re.compile(
    rf"^([A-Z][a-z]{{2}}\s+\d{{1,2}})\s+([A-Z][a-z]{{2}}\s+\d{{1,2}})\s+"
    rf"(.*?)\s+(-\s?)?{AMT}\s*$"
)
# Generic other-bank line: "Oct 13  SOME MERCHANT, CITY ST $181.00"
GEN_ROW = re.compile(rf"^([A-Z][a-z]{{2}}\s+\d{{1,2}})\s+(.*?)\s+(-\s?)?{AMT}\s*$")
# Undated section line: "Interest Charge on Purchases $145.66" (mixed case OK)
BARE_ROW = re.compile(rf"^([A-Za-z][A-Za-z]+(?:\s+[A-Za-z]+){{0,6}}?)\s+(-\s?)?{AMT}\s*$")
# Billing cycle: "Sep 19, 2026 - Oct 19, 2026"
CYCLE = re.compile(
    r"([A-Z][a-z]{2}\s+\d{1,2},\s*\d{4})\s*[-\u2013]\s*([A-Z][a-z]{2}\s+\d{1,2},\s*\d{4})"
)
CARD4 = re.compile(r"ending in\s+(\d{4})")
ACCT_HDR = re.compile(r"^([A-Z][A-Z .'\u2019-]+?)\s*#(\d{4})\s*:\s*(.*)$")
# Payment = description STARTS with a payment keyword (e.g. "CAPITAL ONE AUTOPAY
# PYMT"); merchants like "CONED BILL PAYMENT" contain the word but are spend.
PAYMENT_START = re.compile(
    r"^(CAPITAL ONE\s+)?(AUTOPAY|PAYMENT|PAYMENT RECEIVED|PYMT|ACH (CREDIT|DEPOSIT)|DEPOSIT|REFUND)"
)
FEE_WORDS = re.compile(r"\b(INTEREST|LATE FEE|ANNUAL FEE|NSF|OVERLIMIT FEE)\b")


@dataclass
class Txn:
    date: str          # YYYY-MM-DD
    description: str
    amount: float      # always positive; kind tells direction
    kind: str          # spend | payment | fee


# ---------------------------------------------------------------------- helpers
def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _date(ymd: str, year: int, start_month: int) -> str:
    """Resolve a bare 'Mon DD' against the cycle year.

    Capital One cycles cross months (Sep 19 – Oct 19); a 'Sep 30' charge in an
    October statement is from the prior year. Months before the cycle start
    month get year-1.
    """
    mon = MONTHS[ymd[:3].lower()]
    day = int(ymd.split()[-1])
    if mon < start_month:
        year -= 1
    return f"{year}-{mon:02d}-{day:02d}"


def _cycle(text: str) -> tuple[int, int, str]:
    """Return (year, cycle-start month, cycle-end ISO date) from the header."""
    m = CYCLE.search(text)
    if m:
        start = re.sub(r"\s+", " ", m.group(1))
        end = re.sub(r"\s+", " ", m.group(2))
        end_mon = MONTHS[end[:3].lower()]
        end_day = int(re.search(r"(\d{1,2}),", end).group(1))
        year = int(end.split(",")[-1])
        start_mon = MONTHS[start[:3].lower()]
        return year, start_mon, f"{year}-{end_mon:02d}-{end_day:02d}"
    y = datetime.now().year
    return y, 1, f"{y}-12-31"


# ------------------------------------------------------------------------ parse
def parse_pdf(path: Path, fallback_account: str | None) -> tuple[list[Txn], str]:
    txns: list[Txn] = []
    with pdfplumber.open(path) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)

    year, start_mon, cycle_end = _cycle(text)
    card4 = CARD4.search(text)
    default_acct = fallback_account or (
        f"Capital One {card4.group(1)}" if card4 else "Credit Card"
    )

    section: str | None = None   # payment | spend | fee
    acct = default_acct
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith(("total ", "amount enclosed", "page ", "trans date",
                           "visit capitalone.com", "interest charge calculation")):
            continue

        # Standalone section headers (Capital One)
        if low in ("fees", "interest charged", "interest charge calculation"):
            section = "fee"
            continue

        # Section / account headers (Capital One style) — track section only;
        # one CSV = one card account, so the account name comes from the card.
        m = ACCT_HDR.match(line)
        if m:
            section = "payment" if "payments" in m.group(3).lower() else "spend"
            continue

        # Dated transaction line (Capital One: two dates)
        m = CAP_ROW.match(line)
        if m:
            desc = _clean(m.group(3))
            amt = float(m.group(5).replace(",", ""))
            if amt == 0.0:
                continue
            if PAYMENT_START.match(desc.upper()) or m.group(4):
                kind = "payment"
            elif section == "fee" or FEE_WORDS.search(desc):
                kind = "fee"
            else:
                kind = "spend"
            txns.append(Txn(_date(m.group(1), year, start_mon), desc, amt, kind))
            continue

        # Dated line (other banks: one date)
        m = GEN_ROW.match(line)
        if m and len(_clean(m.group(2))) >= 4:
            desc = _clean(m.group(2))
            amt = float(m.group(4).replace(",", ""))
            if amt == 0.0:
                continue
            if FEE_WORDS.search(desc):
                kind = "fee"
            elif PAYMENT_START.match(desc.upper()) or m.group(3):
                kind = "payment"
            else:
                kind = "spend"
            txns.append(Txn(_date(m.group(1), year, start_mon), desc, amt, kind))
            continue

        # Undated amount line inside payment/fee sections (e.g. Interest Charge)
        if section in ("payment", "fee"):
            m = BARE_ROW.match(line)
            if m and len(_clean(m.group(1))) >= 4:
                amt = float(m.group(3).replace(",", ""))
                if amt == 0.0:
                    continue
                kind = "fee" if section == "fee" else "payment"
                txns.append(Txn(cycle_end, _clean(m.group(1)), amt, kind))

    # dedupe identical rows (statements sometimes repeat a page)
    seen: set[tuple[str, str, float]] = set()
    uniq: list[Txn] = []
    for t in txns:
        key = (t.date, t.description, t.amount)
        if key not in seen:
            seen.add(key)
            uniq.append(t)
    return uniq, acct


# ------------------------------------------------------------------------ rules
def load_rules(path: Path) -> tuple[list[tuple[re.Pattern, str]], str]:
    if path.is_file():
        data = json.loads(path.read_text())
        rules = [(re.compile(r["match"], re.IGNORECASE), r["category"])
                 for r in data.get("rules", [])]
        return rules, data.get("default_category", "Uncategorized")
    return [], "Uncategorized"


def categorize(t: Txn, rules, default: str) -> str:
    if t.kind == "payment":
        return "Payments"
    if t.kind == "fee":
        return "Fees"
    for pat, cat in rules:
        if pat.search(t.description):
            return cat
    return default


def add_rule(rules_path: Path, pattern: str, category: str) -> None:
    data = (json.loads(rules_path.read_text()) if rules_path.is_file()
            else {"default_category": "Uncategorized", "rules": []})
    data["rules"] = [r for r in data.get("rules", [])
                     if r["match"].upper() != pattern.upper()]
    data["rules"].append({"match": pattern, "category": category})
    rules_path.parent.mkdir(parents=True, exist_ok=True)
    rules_path.write_text(json.dumps(data, indent=2) + "\n")
    print(f"Saved rule: {pattern} -> {category}  ({rules_path})")


# ------------------------------------------------------------------------ main
def main() -> None:
    ap = argparse.ArgumentParser(description="PDF statements -> Firefly III CSV")
    ap.add_argument("pdfs", nargs="*", type=Path, help="statement PDF file(s)")
    ap.add_argument("--account", help="account name for CSV (default: auto-detected)")
    ap.add_argument("--rules", type=Path,
                    default=Path(__file__).resolve().parent / "rules.json")
    ap.add_argument("--out-dir", type=Path, default=None)
    ap.add_argument("--dry-run", action="store_true", help="print rows, don't write CSV")
    ap.add_argument("--add-rule", metavar="PATTERN=CATEGORY",
                    help="save a new merchant rule and exit")
    args = ap.parse_args()

    if args.add_rule:
        if "=" not in args.add_rule:
            sys.exit("--add-rule needs PATTERN=CATEGORY, e.g. MCDONALD=Fast Food")
        pattern, category = (s.strip() for s in args.add_rule.split("=", 1))
        add_rule(args.rules, pattern, category)
        return
    if not args.pdfs:
        ap.print_help()
        return

    rules, default_cat = load_rules(args.rules)

    for pdf in args.pdfs:
        if not pdf.is_file():
            print(f"!! missing file: {pdf}")
            continue
        print(f"\n== {pdf.name}")
        txns, acct = parse_pdf(pdf, args.account)
        if not txns:
            print("   no transactions found — send me a sample so I can add a "
                  "parser for this bank")
            continue

        rows = []
        for t in sorted(txns, key=lambda x: x.date):
            ftype = "transfer" if t.kind == "payment" else "expense"
            rows.append([t.date, t.description, ftype, f"{t.amount:.2f}",
                         categorize(t, rules, default_cat), acct, "USD"])

        spend_by_cat: dict[str, float] = {}
        paid_total = 0.0
        for r in rows:
            amt = float(r[3])
            if r[2] == "transfer":
                paid_total += amt
            else:
                spend_by_cat[r[4]] = spend_by_cat.get(r[4], 0.0) + amt
        for cat, total in sorted(spend_by_cat.items(), key=lambda kv: -kv[1]):
            print(f"   {cat:<18} ${total:>10,.2f}")
        if paid_total:
            print(f"   {'Payments in':<18} ${paid_total:>10,.2f}  (not counted as spend)")
        print(f"   {'Total spend':<18} ${sum(spend_by_cat.values()):>10,.2f}")

        if args.dry_run:
            for r in rows:
                print("   |", " | ".join(r))
            continue

        out_dir = args.out_dir or pdf.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{pdf.stem}.firefly.csv"
        with out.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["Date", "Description", "Type", "Amount",
                        "Category", "Account", "Currency"])
            w.writerows(rows)
        print(f"   wrote {out}")


if __name__ == "__main__":
    main()
