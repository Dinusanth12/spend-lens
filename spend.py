#!/usr/bin/env python3
"""spend-lens: turn bank CSV exports into a spending report you can actually read.

    python spend.py report statements/*.csv            -> report.html
    python spend.py uncategorized statements/*.csv     -> merchants no rule matched yet

Reads RBC, TD-style headerless files and most other bank exports (a date, a description and either one
amount column or separate withdrawal and deposit columns). Sorts every purchase into a category with
the keyword rules in rules.toml, finds charges that repeat every month, and writes one self-contained
HTML page. Everything runs on your computer; nothing is uploaded anywhere.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import io
import re
import statistics
import sys
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent


@dataclass
class Txn:
    date: dt.date
    desc: str
    amount: float          # negative = money out, positive = money in
    category: str = ""
    merchant: str = ""


# ---------------------------------------------------------------- reading exports

def parse_date(s: str, dayfirst: bool = False) -> dt.date | None:
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d-%b-%Y", "%b %d, %Y", "%d %b %Y", "%Y%m%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2}|\d{4})", s)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y += 2000 if y < 100 else 0
        mo, d = (b, a) if dayfirst else (a, b)
        if mo > 12 and d <= 12:
            mo, d = d, mo
        try:
            return dt.date(y, mo, d)
        except ValueError:
            return None
    return None


def parse_amount(s: str) -> float | None:
    t = s.strip().replace("$", "").replace(",", "").replace("CAD", "").strip()
    if not t:
        return None
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


HEAD = {
    "date": re.compile(r"^(transaction |posted |posting )?date$|^date posted$", re.I),
    "desc": re.compile(r"^(description( 1)?|merchant|payee|details|name|transaction|memo)$", re.I),
    "desc2": re.compile(r"^description 2$", re.I),
    "amount": re.compile(r"^(amount|cad\$|cad|value|transaction amount)$", re.I),
    "out": re.compile(r"^(withdrawals?|debits?|money out|paid out)( \(\$\))?$", re.I),
    "in": re.compile(r"^(deposits?|credits?|money in|paid in)( \(\$\))?$", re.I),
}


def read_csv(text: str, dayfirst: bool = False, flip: bool = False) -> list[Txn]:
    rows = [r for r in csv.reader(io.StringIO(text.lstrip("﻿"))) if any(c.strip() for c in r)]
    if not rows:
        return []
    cols: dict[str, int] = {}
    head = [c.strip() for c in rows[0]]
    for i, h in enumerate(head):
        for key, pat in HEAD.items():
            if key not in cols and pat.match(h):
                cols[key] = i
    if "date" in cols and "desc" in cols and ("amount" in cols or "out" in cols):
        body = rows[1:]
    elif parse_date(rows[0][0], dayfirst):
        # Headerless export (TD and others): date, description, withdrawal, deposit[, balance].
        cols, body = {"date": 0, "desc": 1, "out": 2, "in": 3}, rows
    else:
        raise ValueError(f"could not find date, description and amount columns in: {', '.join(head)}")

    out = []
    for r in body:
        get = lambda k: r[cols[k]] if k in cols and cols[k] < len(r) else ""
        d = parse_date(get("date"), dayfirst)
        if not d:
            continue
        desc = " ".join(x for x in (get("desc").strip(), get("desc2").strip()) if x)
        if "amount" in cols:
            amt = parse_amount(get("amount"))
            if amt is None:
                continue
            amt = -amt if flip else amt
        else:
            o, i = parse_amount(get("out")) or 0.0, parse_amount(get("in")) or 0.0
            if not o and not i:
                continue
            amt = i - abs(o)
        out.append(Txn(d, desc, round(amt, 2)))
    return out


# ---------------------------------------------------------------- sorting into categories

def load_rules(path: Path) -> dict:
    cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    cats = {name: [k.lower() for k in words] for name, words in cfg.get("categories", {}).items()}
    return {"categories": cats, "ignore": [p.lower() for p in cfg.get("ignore", {}).get("patterns", [])],
            "budget": {k: float(v) for k, v in cfg.get("budget", {}).items()}}


def merchant_of(desc: str) -> str:
    t = re.sub(r"[^a-z& ]+", " ", desc.lower())
    t = re.sub(r"\b(purchase|pos|interac|visa|debit|retail|payment|pre-?authorized|card|www|com|ca|inc|ltd|on|qc|bc|ab)\b", " ", t)
    words = [w for w in t.split() if len(w) > 1]
    return " ".join(words[:2]) or desc.strip().lower()[:24]


def categorize(txns: list[Txn], rules: dict) -> list[Txn]:
    kept = []
    for t in txns:
        low = t.desc.lower()
        if any(p in low for p in rules["ignore"]):
            continue                                     # transfers between your own accounts, card payments
        t.merchant = merchant_of(t.desc)
        if t.amount > 0:
            t.category = "Money in"
        else:
            t.category = next((name for name, words in rules["categories"].items()
                               if any(w in low for w in words)), "Uncategorized")
        kept.append(t)
    return kept


# ---------------------------------------------------------------- the numbers

def month_of(d: dt.date) -> str:
    return d.strftime("%Y-%m")


def summarize(txns: list[Txn], rules: dict, month: str | None = None) -> dict:
    spend = [t for t in txns if t.amount < 0]
    months = sorted({month_of(t.date) for t in txns})
    by_month = {m: {"out": 0.0, "in": 0.0} for m in months}
    for t in txns:
        by_month[month_of(t.date)]["out" if t.amount < 0 else "in"] += abs(t.amount)

    focus = month or (months[-1] if months else "")
    prior = [m for m in months if m < focus]
    cat_month, cat_prior = defaultdict(float), defaultdict(float)
    for t in spend:
        m = month_of(t.date)
        if m == focus:
            cat_month[t.category] += -t.amount
        elif m in prior:
            cat_prior[t.category] += -t.amount
    cats = sorted(set(cat_month) | set(cat_prior), key=lambda c: -cat_month.get(c, 0))
    categories = [{"name": c, "month": round(cat_month.get(c, 0), 2),
                   "average": round(cat_prior.get(c, 0) / len(prior), 2) if prior else None,
                   "budget": rules["budget"].get(c)} for c in cats]

    merchants = defaultdict(lambda: {"total": 0.0, "count": 0, "category": ""})
    for t in spend:
        m = merchants[t.merchant]
        m["total"] += -t.amount
        m["count"] += 1
        m["category"] = t.category
    top = sorted(({"name": k, **v} for k, v in merchants.items()), key=lambda x: -x["total"])[:15]

    return {"months": months, "focus": focus, "prior": prior, "by_month": by_month, "categories": categories,
            "top": top, "recurring": recurring(spend),
            "uncategorized": sorted({t.merchant for t in spend if t.category == "Uncategorized"}),
            "first": min((t.date for t in txns), default=None), "last": max((t.date for t in txns), default=None)}


def recurring(spend: list[Txn]) -> list[dict]:
    """One charge a month from the same merchant, at a steady price, in 3+ months: subscriptions, phone, gym.
    Several purchases a month (coffee, transit top-ups) are habits, not repeating charges, even when the
    monthly totals happen to look alike."""
    groups = defaultdict(list)
    for t in spend:
        groups[t.merchant].append(t)
    out = []
    for name, ts in groups.items():
        per_month = defaultdict(list)
        for t in ts:
            per_month[month_of(t.date)].append(-t.amount)
        if len(per_month) < 3:
            continue
        single = [v[0] for v in per_month.values() if len(v) == 1]
        if len(single) / len(per_month) < 0.75:
            continue
        med = statistics.median(single)
        steady = sum(1 for a in single if abs(a - med) <= max(1.0, 0.15 * med))
        if steady / len(single) >= 0.75:
            out.append({"name": name, "monthly": round(med, 2), "months": len(per_month),
                        "yearly": round(med * 12, 2), "category": ts[-1].category,
                        "last": max(t.date for t in ts).isoformat()})
    return sorted(out, key=lambda r: -r["yearly"])


# ---------------------------------------------------------------- the report

def money(v: float) -> str:
    return f"${v:,.2f}"


def bar(v: float, top: float) -> str:
    pct = 0 if top <= 0 else max(1.5, 100 * v / top)
    return f'<div class="bar" style="width:{pct:.1f}%"></div>'


def render(s: dict) -> str:
    e = html.escape
    label = lambda m: dt.datetime.strptime(m, "%Y-%m").strftime("%b %Y")
    months_html = ""
    top_out = max((v["out"] for v in s["by_month"].values()), default=0)
    for m in s["months"]:
        v = s["by_month"][m]
        net = v["in"] - v["out"]
        months_html += (f'<tr title="{label(m)}: spent {money(v["out"])}, money in {money(v["in"])}">'
                        f'<td>{label(m)}</td><td class="num">{money(v["out"])}</td><td class="num">{money(v["in"])}</td>'
                        f'<td class="num {"neg" if net < 0 else ""}">{"-" if net < 0 else ""}{money(abs(net))}</td>'
                        f'<td class="barcell">{bar(v["out"], top_out)}</td></tr>')

    cat_top = max((c["month"] for c in s["categories"]), default=0)
    cats_html = ""
    for c in s["categories"]:
        avg = c["average"]
        if avg is None or avg == 0:
            change = '<span class="muted">new</span>' if c["month"] else '<span class="muted">none</span>'
        else:
            diff = c["month"] - avg
            change = ('<span class="muted">same</span>' if abs(diff) < 0.5 else
                      f'<span class="{"up" if diff > 0 else "down"}">{"+" if diff > 0 else "-"}{money(abs(diff))}</span>')
        note = ""
        if c["budget"] is not None:
            left = c["budget"] - c["month"]
            note = (f'<span class="over">over budget by {money(-left)}</span>' if left < 0
                    else f'<span class="muted">{money(left)} left of {money(c["budget"])}</span>')
        cats_html += (f'<tr title="{e(c["name"])}: {money(c["month"])} this month">'
                      f'<td>{e(c["name"])}</td><td class="num">{money(c["month"])}</td>'
                      f'<td class="num">{money(avg) if avg is not None else "<span class=muted>n/a</span>"}</td>'
                      f'<td class="num">{change}</td><td class="barcell">{bar(c["month"], cat_top)}{note}</td></tr>')

    rec_total = sum(r["monthly"] for r in s["recurring"])
    rec_html = "".join(f'<tr><td>{e(r["name"].title())}</td><td>{e(r["category"])}</td><td class="num">{money(r["monthly"])}</td>'
                       f'<td class="num">{r["months"]}</td><td class="num">{money(r["yearly"])}</td><td>{r["last"]}</td></tr>'
                       for r in s["recurring"]) or '<tr><td colspan="6" class="muted">No repeating charges found yet. This needs at least three months of statements.</td></tr>'
    top_html = "".join(f'<tr><td>{e(t["name"].title())}</td><td>{e(t["category"])}</td><td class="num">{t["count"]}</td>'
                       f'<td class="num">{money(t["total"])}</td></tr>' for t in s["top"])
    spent_total = sum(v["out"] for v in s["by_month"].values())
    in_total = sum(v["in"] for v in s["by_month"].values())
    n = max(1, len(s["months"]))
    unc = s["uncategorized"]
    unc_html = (f'<p class="muted">{len(unc)} {"merchant has" if len(unc) == 1 else "merchants have"} no category yet. Run <code>python spend.py uncategorized</code> '
                f'and add their names to rules.toml.</p>') if unc else ""
    period = f'{s["first"]:%b %d, %Y} to {s["last"]:%b %d, %Y}' if s["first"] else "no transactions"
    focus = label(s["focus"]) if s["focus"] else ""
    vs = f'compared with your average over the {len(s["prior"])} months before' if s["prior"] else "no earlier months to compare yet"

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Spending report</title>
<style>
:root {{ --bg:#0C0E12; --surface:#14171C; --ink:#ECEFF3; --muted:#9aa3ad; --line:rgba(236,239,243,.09); --accent:#34D39A; --warn:#F08A6C; }}
* {{ box-sizing:border-box; margin:0; padding:0; }}
body {{ background:var(--bg); color:var(--ink); font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; padding:clamp(1rem,4vw,3rem); }}
main {{ max-width:1000px; margin:0 auto; }}
h1 {{ font:500 clamp(1.8rem,4vw,2.6rem)/1.1 Georgia,serif; }}
h2 {{ font:500 1.3rem Georgia,serif; margin:2.4rem 0 .3rem; }}
.sub, .muted {{ color:var(--muted); }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:.8rem; margin-top:1.4rem; }}
.card {{ background:var(--surface); border:1px solid var(--line); border-radius:12px; padding:1rem 1.1rem; }}
.card b {{ display:block; font:500 1.6rem Georgia,serif; }}
.card span {{ color:var(--muted); font-size:.85rem; }}
table {{ width:100%; border-collapse:collapse; margin-top:.8rem; }}
th, td {{ text-align:left; padding:.5rem .6rem; border-bottom:1px solid var(--line); vertical-align:middle; }}
th {{ color:var(--muted); font-weight:600; font-size:.8rem; text-transform:uppercase; letter-spacing:.05em; }}
.num {{ text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }}
.barcell {{ width:32%; }}
.bar {{ height:10px; background:var(--accent); border-radius:0 4px 4px 0; }}
.barcell span {{ display:block; font-size:.78rem; margin-top:.25rem; }}
tr:hover td {{ background:rgba(236,239,243,.03); }}
.up, .over, .neg {{ color:var(--warn); }} .down {{ color:var(--accent); }}
code {{ background:var(--surface); padding:.1rem .35rem; border-radius:5px; }}
footer {{ margin-top:2.6rem; color:var(--muted); font-size:.85rem; }}
@media print {{ body {{ background:#fff; color:#000; }} .card {{ background:#fff; }} }}
</style></head><body><main>
<h1>Spending report</h1>
<p class="sub">{period}</p>
<div class="cards">
  <div class="card"><b>{money(spent_total)}</b><span>spent in total</span></div>
  <div class="card"><b>{money(spent_total / n)}</b><span>spent per month on average</span></div>
  <div class="card"><b>{money(in_total)}</b><span>money in</span></div>
  <div class="card"><b>{money(rec_total)}</b><span>a month in repeating charges</span></div>
</div>

<h2>Month by month</h2>
<table><thead><tr><th>Month</th><th class="num">Spent</th><th class="num">Money in</th><th class="num">Net</th><th>Compared</th></tr></thead>
<tbody>{months_html}</tbody></table>

<h2>Where it went in {focus}</h2>
<p class="sub">Each category {vs}.</p>
<table><thead><tr><th>Category</th><th class="num">{focus}</th><th class="num">Monthly average</th><th class="num">Change</th><th>Compared</th></tr></thead>
<tbody>{cats_html}</tbody></table>
{unc_html}

<h2>Charges that repeat every month</h2>
<p class="sub">Same merchant, steady price, at least three months. Cancel the ones you forgot about.</p>
<table><thead><tr><th>Merchant</th><th>Category</th><th class="num">Per month</th><th class="num">Months seen</th><th class="num">Per year</th><th>Last charge</th></tr></thead>
<tbody>{rec_html}</tbody></table>

<h2>Where you spend the most</h2>
<table><thead><tr><th>Merchant</th><th>Category</th><th class="num">Purchases</th><th class="num">Total</th></tr></thead>
<tbody>{top_html}</tbody></table>

<footer>Made with spend-lens on your own computer. Nothing was uploaded.</footer>
</main></body></html>
"""


# ---------------------------------------------------------------- main

def load_all(paths: list[str], dayfirst: bool, flip: bool) -> list[Txn]:
    txns, seen = [], set()
    for p in paths:
        for t in read_csv(Path(p).read_text(encoding="utf-8-sig", errors="replace"), dayfirst, flip):
            key = (t.date, t.desc, t.amount)
            if key not in seen:                          # the same statement exported twice
                seen.add(key)
                txns.append(t)
    return sorted(txns, key=lambda t: t.date)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["report", "uncategorized"])
    ap.add_argument("files", nargs="+", help="CSV exports from your bank")
    ap.add_argument("--rules", default=str(ROOT / "rules.toml"))
    ap.add_argument("--out", default="report.html")
    ap.add_argument("--month", help="month to break down, as YYYY-MM (default: the latest)")
    ap.add_argument("--dayfirst", action="store_true", help="dates are written day first, like 31/12/2026")
    ap.add_argument("--flip", action="store_true", help="your export shows purchases as positive numbers")
    a = ap.parse_args(argv)

    rules = load_rules(Path(a.rules))
    txns = categorize(load_all(a.files, a.dayfirst, a.flip), rules)
    if not txns:
        print("No transactions found in those files.")
        return 1
    s = summarize(txns, rules, a.month)
    if a.command == "uncategorized":
        print("\n".join(s["uncategorized"]) or "Every purchase has a category.")
        return 0
    Path(a.out).write_text(render(s), encoding="utf-8")
    spent = sum(v["out"] for v in s["by_month"].values())
    print(f"{len(txns)} transactions, {len(s['months'])} months, {money(spent)} spent, "
          f"{len(s['recurring'])} repeating charges, {len(s['uncategorized'])} without a category")
    print(f"Report: {Path(a.out).resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
