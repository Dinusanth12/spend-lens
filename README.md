# spend-lens

[![tests](https://github.com/Dinusanth12/spend-lens/actions/workflows/tests.yml/badge.svg)](https://github.com/Dinusanth12/spend-lens/actions/workflows/tests.yml)

Turns the CSV files your bank lets you download into one spending report you can read in a minute: where the money went this month compared with your usual, which charges repeat every month, and where you spend the most.

It runs on your computer. Your statements are never uploaded anywhere, and the `.gitignore` keeps them out of git.

![Sample report](docs/report.png)

The picture comes from [a made-up statement](examples/sample-rbc.csv). Open the [full sample report](docs/sample-report.html) to see every section.

## Use it

Python 3.11 or newer, nothing to install.

1. Download your transactions as CSV from online banking (RBC calls it Download Transactions; most banks have the same thing on the account page).
2. Run:

```
python spend.py report statements/*.csv
```

3. Open `report.html`.

To see which merchants still have no category:

```
python spend.py uncategorized statements/*.csv
```

Add their names to [rules.toml](rules.toml) and run the report again.

| Option | What it does |
|---|---|
| `--month 2026-11` | Break down a month other than the latest |
| `--out file.html` | Write the report somewhere else |
| `--dayfirst` | Your bank writes dates day first, like 31/12/2026 |
| `--flip` | Your export shows purchases as positive numbers (common for credit cards) |

## What it reads

- RBC exports (`Transaction Date`, `Description 1`, `Description 2`, `CAD$`)
- Headerless exports like TD's (date, description, withdrawal, deposit, balance)
- Most others: any file with a date column, a description column, and either one amount column or separate withdrawal and deposit columns

Downloading overlapping months twice is fine: identical lines are counted once.

## Categories and budgets

[rules.toml](rules.toml) is a plain list of keywords per category, set up for Canadian stores, restaurants, transit and phone companies. A purchase goes to the first category whose keyword appears in its description, so order matters: "uber eats" is listed in Eating out above "uber" in Transit.

Transfers between your own accounts and credit card payments are listed under `[ignore]`, so they never count as spending.

Add a `[budget]` line for any category to see how much is left this month, or how far over you went.

## Repeating charges

A charge counts as repeating when the same merchant bills you once a month, at a steady price, in at least three months. That catches subscriptions, phone plans and gym memberships, and skips habits like coffee or transit top-ups that happen several times a month.

## Tests

```
pip install pytest
python -m pytest -q
```

## License

MIT
