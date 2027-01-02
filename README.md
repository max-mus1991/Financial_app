# Financial App — PDF statement → Firefly III converter

Converts PDF credit-card / bank statements into Firefly III-compatible CSVs,
with automatic merchant → category rules and manual tagging for the rest.

Verified against real Capital One Quicksilver / QuicksilverOne statements
(totals match the printed statement summaries exactly).

## Install

```bash
pip install -r requirements.txt
```

## Usage

```bash
# Convert one statement (writes <name>.firefly.csv next to the PDF)
python pdf2firefly.py statement.pdf

# Batch
python pdf2firefly.py *.pdf

# Preview rows without writing CSV
python pdf2firefly.py statement.pdf --dry-run

# Force a specific account name in the CSV
python pdf2firefly.py statement.pdf --account "Quicksilver 7003"

# Tag a merchant once — saved to rules.json, applies to all future + reruns
python pdf2firefly.py --add-rule "MCDONALD=Fast Food"

# See what's not categorized yet, then tag it:
python pdf2firefly.py statement.pdf --dry-run | grep Uncategorized
python pdf2firefly.py --add-rule "HOCKEYSTICKMAN=Hobby"
python pdf2firefly.py statement.pdf   # rerun to re-categorize
```

## Output CSV (Firefly III import)

| Column    | Notes                                            |
|-----------|--------------------------------------------------|
| Date      | ISO, transaction date (year inferred from cycle) |
| Description | verbatim merchant string                      |
| Type      | `expense` (spend/fees) or `transfer` (payments) |
| Amount    | positive; Firefly III infers direction from type |
| Category  | from rules.json, or `Uncategorized`             |
| Account   | auto-detected card (e.g. `Capital One 7003`)    |
| Currency  | USD                                              |

Firefly III: **Data → Import → CSV** → map columns → run.

## Rules (`rules.json`)

```json
{"match": "MCDONALD", "category": "Fast Food"}
```

- `match` is a case-insensitive regex (plain words fine).
- First matching rule wins; add specific ones before general ones.
- `--add-rule PATTERN=CATEGORY` edits the file for you.
- Payments and fees are categorized automatically (Payments / Fees).

## What it handles

- Capital One card statements (both card + supplemental account sections)
- Two-date (`Trans Date / Post Date`) and single-date layouts
- Interest/fees sections, $0.00 line skipping, duplicate-row dedupe
- Cross-year cycles (Sep 30 charge in an October statement → prior year)
- Generic fallback for other banks (one date + merchant + amount)

## Limitations

- PDFs only (XLSX/CSV exports from your bank work as-is in Firefly III).
- A new bank layout needs one sample PDF — the pattern is added then.
