# Westchester Budgets

Budgets and finances for Westchester County, its cities, towns, villages and
school districts, collected and checked by code.

## Use it

```
pip install -e ".[test]"
python -m westchester_budgets parse BOOK.pdf --out lines.csv   # one budget PDF
python -m westchester_budgets budgets                          # every PDF in documents.csv
python -m westchester_budgets school-books                     # other districts' books, from reference/school_books.csv
python -m westchester_budgets municipal                        # the adopted municipal budgets the finder stored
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
| `enrollment.csv` | Students in each district and charter school, 2015-16 on | State Education Department enrollment files |
| `tax_cap.csv` | School budgets, tax levies and tax levy limits, 2012-13 on. Most years appear twice: as filed before the vote, and as reported a year later. `savings` is money from earlier years put into the budget | State Education Department, Property Tax Report Cards |
| `public_health_costs.csv` | What health insurance costs state and local governments across the country for each hour worked, by quarter | Bureau of Labor Statistics, series CMU3150000000000D |
| `offered.csv` | Which years the state's own pages offer for each school source, loaded or not |
| `prices.csv` | Consumer price index for the New York area by month, from the Bureau of Labor Statistics |
| `steps.csv` | What yearly pay steps add to teachers' pay in each New York district if nobody leaves, worked out from pay by years of experience, 2016-17 on | State Education Department, Personnel Master File |
| `municipal_costs.csv` | What each city, town and village spends on pay, benefits, debt and purchases, 2016 on | State Comptroller, detailed files |
| `general_fund.csv` | What each city, town and village spent from its general fund, by state function code and first digit of the object, 2011 on | State Comptroller, detailed files |
| `towns.csv` | Whether each town has land outside its villages | County boundary maps |
| `village_districts.csv` | School districts serving each village, by share of the village's area | County boundary maps |
| `accounts/statewide.csv` | School general fund spending of every New York district by what it pays for, 2012 on | State Education Department, ST-3 |
| `accounts/spending.csv` | School general fund spending by state account code, 2012 on | State Education Department, ST-3 |
| `accounts/codes.csv` | The state's code dictionary, with the years each code was in use | State Education Department, ST-3 |
| `staff.csv` | Teachers, administrators and other professional staff by job group, with average pay, 2016-17 on. Aides, custodians and office staff are not in it | State Education Department, Personnel Master File |
| `school_headcount.csv` | Everyone each New York school district employs, counted as full-time, 2018-19 on, as filed. Some years are incomplete | National Center for Education Statistics, Common Core of Data |
| `budgets/` | Line items parsed from budget PDFs, with `report.json` on how each checked out | the PDFs in `documents.csv`, and the school budget books listed in `reference/school_books.csv` |
| `sources.json` | Address, date and fingerprint of every download | |
| `problems.json` | Places where a state file does not add up to its own total | |

`finances.csv` holds what governments spent, not what they budgeted.

## Website

GitHub Actions rebuilds and publishes the site after every change to `main` and
after the weekly data refresh. The front page is the county. Every municipality
has an overview with its whole tax bill, and each government and school district
has its own page built from the state data, and a place with a
verified school budget also gets its budget, line by line.

## The rollover estimate

`rollover.py` estimates what last year's budget would cost a year later with the same staff and
services. It splits the budget by what each account buys and raises each part by its own rate: raises
and pay steps, pension rates, insurance premiums, debt schedules, busing contracts or inflation. Rates
that no data file has are in `reference/rates/`, each with the page it was read from. `stated_rollovers.csv`
there lists rollovers and gaps that districts published; the width of the range was set on the rows marked `tuning`, and the rows marked `test` were left for checking it.
For cities, towns and villages only benefits are published, because pay and purchases failed the test.

`reference/book_errors.json` lists budget books whose own printed figures do not agree. A listed book is published with a note
as long as the errors found are exactly the ones listed. To take them all off the site, set `"show": false` there; to take one off,
delete its entry. Then run `municipal` and `school-books`.

Where a district's line budget has been read, health insurance, busing and tuition start from the newest real
spending if the budget line was lower. `spending_test` compares the estimates with what districts spent a year later.
`dependent_revenue.csv` has the revenue of Yonkers schools, which cannot levy taxes and so are in no tax cap report: their gap uses state
aid and the city's contribution. A district's own published rollover is never an input. Busing, BOCES services and tuition also grow by the usual rise in need across the
state (`need`), because held to price alone they came out low in most years. Where no teachers' raise is on file for a year, the
district's last raise is used if it was above the middle one.

The newest year is the budget still ahead. Its levy limit and state aid are not filed yet, so `next_gap` moves this year's money
by the cap and by what limits and aid have usually brought beyond it. A rate the state has only given a range for has `low` and
`high` in `pensions.csv`. When the filings appear in the state's file, the year switches to the filed limit by itself.

## Spending against budget

`overspending.py` compares each adopted general fund budget with what was spent, by category and year: cities, towns and
villages against `general_fund.csv`, schools against `accounts/spending.csv`. Debt payments and transfers between funds are kept
out of the totals. Two categories that miss in opposite directions by similar amounts in most years are joined, because that
is usually one cost filed under two headings; where it happens in one year, the year is marked and not counted. The rules and
their limits are at the top of the file. The results are published as `data/overspending.csv`. The county is left out because its
book and its state report group costs differently.

Yonkers' own website refuses programs. `python -m westchester_budgets bond-budgets` reads its adopted budgets and audited spending
from the official statements it gives bond buyers, into `data/bond_budgets.csv`, with the page of each. A year is left out
if its lines do not add up to the printed total. Nothing is read for Rye, whose statements print budgets but no matching spending.

## The data model

The files in `data/` keep each source as its agency publishes it. `model.py` turns them into one
model, and every page is built from that. `python -m westchester_budgets model` writes it as tables,
which the site also publishes under `data/`:

- `governments`: each government, the month its fiscal year ends and whether it levies property tax.
- `links`: which governments run a municipality, which town a village lies in, and which districts serve it.
- `counts`: residents and students, each saying who is counted.
- `statements`: one row for a government, exact start and end dates, actual or adopted, the funds covered and the source.
- `figures`: the lines of each statement, with category or account code.
- `taxes`: levies and rates by government, town and district.

Dates are never moved to make years match. The state's "2025" is June 2024 to May 2025 for most
villages, July 2024 to June 2025 for schools and January to December 2025 for towns. `model.py` also
holds the only rules for what may be compared, added or divided by a count, and gives a reason when
it refuses. Facts no source supplies are in `reference/`, one row each, never in the code or the pages.

## How figures are checked against each other

`python -m westchester_budgets verify --pages _site` checks that categories add up to
reported totals, that cities and towns do not have more residents than the county, that
a government has one tax levy a year, and that a school general fund is not larger than
all of the district's funds. It then reads the finished pages back and compares every
figure marked `data-fact` with the data. A contradiction stops the site from publishing
and stops the weekly refresh from saving. Unusual jumps in spending are listed as
notices, because a building project can cause one.

It cannot tell whether a label is clear, only whether the number under it is right.

## How a budget is checked

Numbers are assigned to columns by their position on the page. Line items must
then add up to every printed subtotal and to the printed grand total, and every
row must be understood. A book that fails is not written to `data/budgets`.
Where a book contradicts itself, the printed numbers are kept and the
contradiction is listed in `report.json`.

School budget books differ by district, so `school_pdf.py` finds the columns from their headings
and the accounts from the state's codes. The proof is outside the book: the lines have to add up to
the budget the district reported to the state (`tax_cap.csv`), for the book's own year and for the
year it prints beside it. A miss of up to 0.01% is accepted, because books round, and is stated on
the page. A book that fails stays in `data/budgets/report.json` with the reason and is not used. To
add a book, add its address to `reference/school_books.csv`.

City, town and village budgets share no template, so `municipal_pdf.py` finds the
adopted column by its own heading and requires every printed total to equal the
lines above it. A budget with any unexplained total, or any line in no total, is
listed in `data/municipal/report.json` with its first problems and is not
published. Totals that miss by $1 or $2 are treated as rounding and noted.
`data/municipal/read.json` remembers which list of budgets and which code each place was
read with, so the next run reads only the places where one of them changed. Delete the
folder to read everything again.

`python -m westchester_budgets crosscheck` then checks single lines against the other
figures the books print: the change on the same row, and last year's budget in the next
year's book. `data/checks/books.csv` counts the lines confirmed for every budget, and
`data/checks/differences.csv` lists the ones where the other figure differs, which can be
a change made during the year. Its `likely` column gives the likeliest reason; compare the
lines marked "not explained" with the printed page first.

A new school document style needs a `Layout` in `westchester_budgets/budget_pdf.py`.

`budget_parser.py`, `pilot.py` and `assesment_history.py` are the original
scripts. They are unchanged and are not used by the package.

## Union contracts

`python -m westchester_budgets contracts` visits the same websites, and the union sites in
`reference/union_sites.csv`, and lists the contracts they post in `data/contracts/found.csv` with
each one's dates and address. It keeps links, not copies.

- `reference/contract_pages.csv` lists contract pages found by web search on sites that refuse programs.
- `reference/contract_expirations.csv` holds end dates read by hand from statements the program can't
  read, mostly because they use sentences instead of a table: Yonkers and its schools, White Plains,
  Irvington village, North Castle and the county.
- `reference/contract_raises.csv` holds raises the program can't read, mostly from pay tables, and says what each one measures.

`python -m westchester_budgets contract-ends` reads the statements governments give bond buyers, posted at
capmark.org, and lists each union, how many employees it covers and when its contract ends in
`data/contracts/expirations.csv`. Every row has the statement's date and page. It uses each place's
newest readable statement, which for some places is years old. A table is skipped unless every row
is understood; `data/contracts/unread_statements.csv` lists the ones skipped.

`python -m westchester_budgets raises` opens the posted contracts and lists the raise added to the pay
scale on each date in `data/contracts/raises.csv`, with the contract's own words and page. Scans are read
with Tesseract. Yearly steps and longevity come on top of these raises. `data/contracts/unread_contracts.csv`
lists the contracts whose raises it could not read. Contracts on sites that refuse programs are not opened.

Few cities post contracts, but their councils approve each new deal in public. `reference/council_deals.csv`
lists those deals, with the agenda or minutes and the pages to read, and `python -m westchester_budgets council-raises`
reads each one's raises into `data/contracts/council_raises.csv`. `data/contracts/unread_council_deals.csv` lists deals
whose raises the papers leave out. The deals were found by searching the records of the councils and boards in
`reference/council_sites.csv` back to 2019. `council-search` keeps looking: each week it lists new pages about labor
deals in `data/contracts/council_mentions.csv`, and a deal found there is added to `council_deals.csv`. The cities of
Yonkers and Rye, the towns of Greenburgh, Lewisboro, Mamaroneck, Pound Ridge, Rye, Somers and Yorktown, and the villages
of Ardsley, Bronxville, Dobbs Ferry, Harrison, Ossining, Pleasantville, Rye Brook and Tarrytown keep theirs on sites that
refuse programs. A listed raise is the general one; yearly pay steps come on top. For Scarsdale's police and firefighters
it is the raise in top pay. In Mount Vernon's police deal, the 2027 and 2028 raises are for officers in their fifth year and up; newer
officers get set salaries.

School boards mostly keep their records on BoardDocs, which refuses programs, so school raises come from two places.
Districts' own contracts, where a program may open them, are read into `data/contracts/raises.csv`. For the other
districts, `python -m westchester_budgets teacher-raises` reads the yearly tables of the Westchester Putnam School Boards
Association, the group the county's school boards belong to, into `data/contracts/teacher_raises.csv`. **Those tables are the association's
summary, not the contracts**, and cover teachers only. `terms` keeps the table's wording; `raise_percent` is filled only
where one raise applies to the whole pay scale. Where both exist, use the contract. A new edition comes out each spring;
add its address to `reference/teacher_raise_tables.csv`.

What employees pay toward health insurance is stored the same way. `python -m westchester_budgets teacher-insurance`
reads the association's insurance tables into `data/contracts/teacher_insurance.csv` (teachers' share of the premium;
`employee_percent` is blank where the share depends on when someone was hired, and `terms` has the wording).
`reference/contract_insurance.csv` holds the shares written in contracts, copied by hand with the page, for teachers and
other unions. The last column of the April 2026 insurance table is headed "x"; it is read as 2028-29, the year that follows.

The state labor board's library of contracts (perb.ny.gov/collective-bargaining-agreements) turns programs away.

## Budget documents

`python -m westchester_budgets websites` lists each place's official website, and
`python -m westchester_budgets find` visits them and downloads the budget PDFs they
link to. It obeys robots.txt, waits between requests, and stops when a site refuses
it. `.github/workflows/find-budgets.yml` runs both every Wednesday and stores new
PDFs in this repo's releases (`documents-county`, `documents-city` and so on).

- `data/documents/found.csv` lists each document, where it came from and its fingerprint.
- `data/documents/visits.csv` says how each visit went, including the sites that refused.
- `website_fixes.csv` corrects addresses that have moved.

The year and stage (adopted, proposed, tentative) come from the wording of the link.
They have not been checked against the document.
