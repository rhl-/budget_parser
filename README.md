# Westchester Budgets

Budgets and finances for Westchester County, its cities, towns, villages and
school districts, collected and checked by code.

## Use it

```
pip install -e ".[test]"
python -m westchester_budgets parse BOOK.pdf --out lines.csv   # one budget PDF
python -m westchester_budgets budgets                          # every PDF in documents.csv
python -m westchester_budgets data                             # download the state data
python -m westchester_budgets site                             # build the website in _site
pytest
```

## What is in `data/`

| File | Contents | Source |
|---|---|---|
| `places.csv` | 95 governments and districts, with the code each state agency uses | all of the below |
| `filings.csv` | Year-end totals, debt, population or enrollment, 2011 on | State Comptroller |
| `finances.csv` | Actual revenues and spending by category, 2011 on. Zero amounts are left out | State Comptroller |
| `school_aid.csv` | State aid by category as enacted, 1996-97 on | data.ny.gov 9pb8-dg53 |
| `tax_levies.csv` | Tax levies and rates for each municipality and school district pair | data.ny.gov iq85-sdzs |
| `budgets/` | Line items parsed from budget PDFs, with `report.json` on how each checked out | the PDFs in `documents.csv` |
| `sources.json` | Address, date and fingerprint of every download | |
| `problems.json` | Places where a state file does not add up to its own total | |

`finances.csv` holds what governments spent, not what they budgeted.

## Website

GitHub Actions rebuilds and publishes the site after every change to `main` and
after the weekly data refresh. Add a place by listing it in `PUBLISHED` in
`westchester_budgets/site.py`, once its page has been looked over.

## How a budget is checked

Numbers are assigned to columns by their position on the page. Line items must
then add up to every printed subtotal and to the printed grand total, and every
row must be understood. A book that fails is not written to `data/budgets`.
Where a book contradicts itself, the printed numbers are kept and the
contradiction is listed in `report.json`.

A new document style needs a `Layout` in `westchester_budgets/budget_pdf.py`.

`budget_parser.py`, `pilot.py` and `assesment_history.py` are the original
scripts. They are unchanged and are not used by the package.
