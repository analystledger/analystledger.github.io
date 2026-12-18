"""Quarterly fundamentals for every stock on the site, from SEC XBRL "frames".

One frames request returns a single concept for ALL US filers for one period, so
about 50 requests cover every stock. Refreshed at most once every 6 days (pass
--force to override). Foreign filers (20-F/6-K, e.g. TSM, STM) have no US-GAAP
quarterly data and are left out.

Output: data/fundamentals.json
  {"updated", "quarter": "CY2026Q3", "stocks": {TICKER: {
      q, rev, rev_prev, rev_g, eps, eps_prev, eps_g, ni, margin,
      ocf, ocf_year, debt, equity, de}}}
"""
import datetime as dt
import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, DOCS, load_json, save_json  # noqa: E402

OUT = os.path.join(DATA, "fundamentals.json")
UA = {"User-Agent": "Analyst Ledger research bot contact@analystledger.com"}
REV = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
       "RevenuesNetOfInterestExpense"]
DEBT = ["LongTermDebt", "LongTermDebtNoncurrent"]
EQUITY = ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]


def get(url):
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=60)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            time.sleep(0.15)          # SEC allows 10 requests/second
            return r.json()
        except requests.RequestException:
            time.sleep(2 * (i + 1))
    return None


def frame(concept, unit, period):
    d = get(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{concept}/{unit}/{period}.json")
    return {str(x["cik"]).zfill(10): x["val"] for x in (d or {}).get("data", [])}


def quarters(today, n=6):
    """Last n completed calendar quarters, newest first, as (year, q)."""
    y, q = today.year, (today.month - 1) // 3 + 1
    out = []
    for _ in range(n):
        q -= 1
        if q == 0:
            y, q = y - 1, 4
        out.append((y, q))
    return out


def first(frames, cik):
    for f in frames:
        if cik in f:
            return f[cik]
    return None


def pct(a, b):
    if a is None or b in (None, 0):
        return None
    return round((a / b - 1) * 100 * (1 if b > 0 else -1), 1)


def main():
    force = "--force" in sys.argv
    old = load_json(OUT, {}) or {}
    if not force and old.get("updated"):
        age = (dt.date.today() - dt.date.fromisoformat(old["updated"])).days
        if age < 6:
            print(f"Fundamentals are {age} days old; skipping (use --force)")
            return
    tickers = sorted(f[:-5].upper() for f in os.listdir(os.path.join(DOCS, "data", "hist"))
                     if f.endswith(".json") and f != "consensus.json")
    m = get("https://www.sec.gov/files/company_tickers.json")
    if not m:
        print("SEC ticker map unavailable; keeping previous file")
        return
    cik = {v["ticker"].replace("-", ".").upper(): str(v["cik_str"]).zfill(10) for v in m.values()}

    qs = quarters(dt.date.today())
    rev, eps, ni = {}, {}, {}
    for y, q in qs:
        p = f"CY{y}Q{q}"
        rev[(y, q)] = [frame(c, "USD", p) for c in REV]
        eps[(y, q)] = frame("EarningsPerShareDiluted", "USD-per-shares", p)
        ni[(y, q)] = frame("NetIncomeLoss", "USD", p)
    inst = [f"CY{y}Q{q}I" for y, q in qs[:3]]
    debt = [[frame(c, "USD", p) for c in DEBT] for p in inst]
    equity = [[frame(c, "USD", p) for c in EQUITY] for p in inst]
    ocf = {yr: frame("NetCashProvidedByUsedInOperatingActivities", "USD", f"CY{yr}")
           for yr in (dt.date.today().year - 1, dt.date.today().year - 2)}

    stocks = {}
    for t in tickers:
        c = cik.get(t)
        if not c:
            continue
        latest = next(((y, q) for y, q in qs[:3] if first(rev[(y, q)], c) is not None), None)
        if not latest:
            continue
        y, q = latest
        r_now, r_prev = first(rev[(y, q)], c), first(rev.get((y - 1, q), []), c)
        e_now, e_prev = eps[(y, q)].get(c), (eps.get((y - 1, q)) or {}).get(c)
        n_now = ni[(y, q)].get(c)
        dbt = next((first(d, c) for d in debt if first(d, c) is not None), None)
        eq = next((first(e, c) for e in equity if first(e, c) is not None), None)
        yr = next((yr for yr in sorted(ocf, reverse=True) if c in ocf[yr]), None)
        stocks[t] = {
            "q": f"Q{q} {y}", "rev": r_now, "rev_prev": r_prev, "rev_g": pct(r_now, r_prev),
            "eps": e_now, "eps_prev": e_prev, "eps_g": pct(e_now, e_prev),
            "ni": n_now, "margin": round(n_now / r_now * 100, 1) if n_now is not None and r_now else None,
            "ocf": ocf[yr][c] if yr else None, "ocf_year": yr,
            "debt": dbt, "equity": eq,
            "de": round(dbt / eq, 2) if dbt is not None and eq and eq > 0 else None,
        }
    save_json(OUT, {"updated": dt.date.today().isoformat(), "quarter": f"CY{qs[0][0]}Q{qs[0][1]}",
                    "source": "SEC EDGAR XBRL frames", "stocks": stocks})
    print(f"Fundamentals: {len(stocks)} of {len(tickers)} stocks")


if __name__ == "__main__":
    main()
