import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import spend  # noqa: E402

RULES = spend.load_rules(spend.ROOT / "rules.toml")

RBC = '''"Account Type","Account Number","Transaction Date","Cheque Number","Description 1","Description 2","CAD$","USD$"
"Chequing","1","11/03/2026","","NETFLIX.COM","","-20.33",""
"Chequing","1","11/04/2026","","UBER CANADA/UBEREATS","TORONTO","-18.50",""
"Chequing","1","11/05/2026","","PAYROLL DEPOSIT","","1450.00",""
"Chequing","1","11/06/2026","","PAYMENT - THANK YOU","","-400.00",""
'''
TD = '''11/30/2026,PRESTO AUTO LOAD,20.00,,1234.56
12/01/2026,E-TRANSFER RECEIVED,,50.00,1284.56
'''
SPLIT = '''Date,Description,Withdrawals,Deposits
2026-12-02,TACO BELL #44,9.99,
2026-12-03,BELL CANADA,85.00,
2026-12-04,REFUND,,12.00
'''


def test_reads_rbc_td_and_split_column_exports():
    rbc = spend.read_csv(RBC)
    assert [t.amount for t in rbc] == [-20.33, -18.50, 1450.0, -400.0]
    assert rbc[1].desc == "UBER CANADA/UBEREATS TORONTO" and rbc[0].date == dt.date(2026, 11, 3)
    td = spend.read_csv(TD)
    assert [(t.desc, t.amount) for t in td] == [("PRESTO AUTO LOAD", -20.0), ("E-TRANSFER RECEIVED", 50.0)]
    split = spend.read_csv(SPLIT)
    assert [t.amount for t in split] == [-9.99, -85.0, 12.0]


def test_flip_and_dayfirst():
    t = spend.read_csv("Date,Description,Amount\n03/04/2026,SHOP,25.00\n", dayfirst=True, flip=True)[0]
    assert t.date == dt.date(2026, 4, 3) and t.amount == -25.0
    assert spend.parse_date("13/04/2026") == dt.date(2026, 4, 13), "an impossible month flips automatically"


def test_categories_respect_order_and_ignore_transfers():
    txns = spend.categorize(spend.read_csv(RBC) + spend.read_csv(SPLIT), RULES)
    cats = {t.desc: t.category for t in txns}
    assert cats["UBER CANADA/UBEREATS TORONTO"] == "Eating out"     # not Transit
    assert cats["TACO BELL #44"] == "Eating out" and cats["BELL CANADA"] == "Phone and internet"
    assert cats["NETFLIX.COM"] == "Subscriptions" and cats["PAYROLL DEPOSIT"] == "Money in"
    assert "PAYMENT - THANK YOU" not in cats, "card payments are not spending"


def txn(day, desc, amount):
    return spend.Txn(dt.date.fromisoformat(day), desc, amount)


def test_repeating_charges_need_one_steady_charge_a_month():
    ts = []
    for m in ("08", "09", "10", "11"):
        ts.append(txn(f"2026-{m}-03", "NETFLIX.COM", -20.33))
        ts += [txn(f"2026-{m}-{d:02d}", "PIZZA PIZZA 129", -20.0) for d in (5, 12)]   # twice a month: a habit
    ts.append(txn("2026-11-20", "ONE OFF STORE", -99.0))
    rec = spend.recurring(spend.categorize(ts, RULES))
    assert [r["name"] for r in rec] == ["netflix"]
    assert rec[0]["monthly"] == 20.33 and rec[0]["yearly"] == 243.96


def test_summary_compares_the_month_with_earlier_months_and_budgets():
    ts = [txn("2026-10-02", "NO FRILLS", -100.0), txn("2026-11-02", "NO FRILLS", -400.0),
          txn("2026-11-03", "TIM HORTONS", -5.0), txn("2026-11-04", "PAYROLL", 1000.0)]
    s = spend.summarize(spend.categorize(ts, RULES), RULES)
    g = next(c for c in s["categories"] if c["name"] == "Groceries")
    assert s["focus"] == "2026-11" and g["month"] == 400.0 and g["average"] == 100.0 and g["budget"] == 350.0
    page = spend.render(s)
    assert "over budget by $50.00" in page and "Where it went in Nov 2026" in page


def test_the_same_statement_twice_is_counted_once(tmp_path):
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_text(RBC, encoding="utf-8")
    b.write_text(RBC, encoding="utf-8")
    assert len(spend.load_all([str(a), str(b)], False, False)) == 4


def test_sample_report_builds(tmp_path):
    out = tmp_path / "r.html"
    assert spend.main(["report", str(spend.ROOT / "examples" / "sample-rbc.csv"), "--out", str(out)]) == 0
    assert "Charges that repeat every month" in out.read_text(encoding="utf-8")
