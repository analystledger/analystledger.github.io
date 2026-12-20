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
VERSION = 2   # bump to force a refresh after a method change
UA = {"User-Agent": "Analyst Ledger research bot contact@analystledger.com"}
REV = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
       "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet",
       "RevenuesNetOfInterestExpense", "RegulatedAndUnregulatedOperatingRevenue"]
# Banks and brokers often report no single revenue line: revenue = net interest income + non-interest income
BANK = ["InterestIncomeExpenseNet", "NoninterestIncome"]
DEBT = ["LongTermDebt", "LongTermDebtNoncurrent"]
EQUITY = ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]


FAILED = []


def get(url):
    for i in range(5):
        try:
            r = requests.get(url, headers=UA, timeout=90)
            if r.status_code == 404:
                return None
            if r.status_code in (403, 429, 500, 502, 503):
                time.sleep(5 * (i + 1))
                continue
            r.raise_for_status()
            time.sleep(0.25)          # stay well under SEC's 10 requests/second
            return r.json()
        except (requests.RequestException, ValueError):
            time.sleep(5 * (i + 1))
    FAILED.append(url)
    print("FAILED", url)
    return None


QDAYS = (75, 105)


def _days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def company_quarters(gaap, concepts, unit="USD"):
    """{(year, q): value} from a company's own 3-month facts (used when SEC frames miss it)."""
    out = {}
    for c in concepts:
        for r in gaap.get(c, {}).get("units", {}).get(unit, []):
            if "start" in r and QDAYS[0] <= _days(r["start"], r["end"]) <= QDAYS[1]:
                e = dt.date.fromisoformat(r["end"])
                k = ((e - dt.timedelta(days=45)).year, ((e - dt.timedelta(days=45)).month - 1) // 3 + 1)
                out.setdefault(k, r["val"])
        if out:
            return out
    return out


def company_fallback(c, qs):
    """Read one company's full SEC facts and build the same fields as the frames path."""
    d = get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{c}.json")
    gaap = (d or {}).get("facts", {}).get("us-gaap", {})
    if not gaap:
        return None
    rev = company_quarters(gaap, REV)
    if not rev:
        nii, non = company_quarters(gaap, BANK[:1]), company_quarters(gaap, BANK[1:])
        rev = {k: nii[k] + non[k] for k in nii if k in non}
    latest = next(((y, q) for y, q in qs[:3] if (y, q) in rev), None)
    if not latest:
        return None
    y, q = latest
    eps = company_quarters(gaap, ["EarningsPerShareDiluted"], "USD/shares")
    ni = company_quarters(gaap, ["NetIncomeLoss", "ProfitLoss"])

    def last_instant(concepts):
        best = None
        for cc in concepts:
            for r in gaap.get(cc, {}).get("units", {}).get("USD", []):
                if "start" not in r and (best is None or r["end"] > best[0]):
                    best = (r["end"], r["val"])
            if best:
                return best[1]
        return None
    ocf, ocf_year = None, None
    for r in gaap.get("NetCashProvidedByUsedInOperatingActivities", {}).get("units", {}).get("USD", []):
        if "start" in r and 350 <= _days(r["start"], r["end"]) <= 380 and r.get("form") in ("10-K", "10-K/A"):
            yr = int(r["end"][:4]) if r["end"][5:7] > "06" else int(r["end"][:4]) - 1
            if ocf_year is None or yr > ocf_year:
                ocf, ocf_year = r["val"], yr
    return build(y, q, rev.get((y, q)), rev.get((y - 1, q)), eps.get((y, q)), eps.get((y - 1, q)),
                 ni.get((y, q)), ocf, ocf_year, last_instant(DEBT), last_instant(EQUITY))


def build(y, q, r_now, r_prev, e_now, e_prev, n_now, ocf, ocf_year, dbt, eq):
    return {
        "q": f"Q{q} {y}", "rev": r_now, "rev_prev": r_prev, "rev_g": pct(r_now, r_prev),
        "eps": e_now, "eps_prev": e_prev, "eps_g": pct(e_now, e_prev),
        "ni": n_now, "margin": round(n_now / r_now * 100, 1) if n_now is not None and r_now else None,
        "ocf": ocf, "ocf_year": ocf_year, "debt": dbt, "equity": eq,
        "de": round(dbt / eq, 2) if dbt is not None and eq and eq > 0 else None,
    }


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
    if not force and old.get("updated") and old.get("version") == VERSION:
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
        nii, non = frame(BANK[0], "USD", p), frame(BANK[1], "USD", p)
        rev[(y, q)].append({k: nii[k] + non[k] for k in nii if k in non})
        eps[(y, q)] = frame("EarningsPerShareDiluted", "USD-per-shares", p)
        ni[(y, q)] = frame("NetIncomeLoss", "USD", p)
    inst = [f"CY{y}Q{q}I" for y, q in qs[:3]]
    debt = [[frame(c, "USD", p) for c in DEBT] for p in inst]
    equity = [[frame(c, "USD", p) for c in EQUITY] for p in inst]
    ocf = {yr: frame("NetCashProvidedByUsedInOperatingActivities", "USD", f"CY{yr}")
           for yr in (dt.date.today().year - 1, dt.date.today().year - 2)}

    stocks, fallback = {}, []
    for t in tickers:
        c = cik.get(t)
        if not c:
            continue
        latest = next(((y, q) for y, q in qs[:3] if first(rev[(y, q)], c) is not None), None)
        if not latest:
            fb = company_fallback(c, qs)
            if fb:
                stocks[t] = fb
                fallback.append(t)
            continue
        y, q = latest
        r_now, r_prev = first(rev[(y, q)], c), first(rev.get((y - 1, q), []), c)
        e_now, e_prev = eps[(y, q)].get(c), (eps.get((y - 1, q)) or {}).get(c)
        n_now = ni[(y, q)].get(c)
        dbt = next((first(d, c) for d in debt if first(d, c) is not None), None)
        eq = next((first(e, c) for e in equity if first(e, c) is not None), None)
        yr = next((yr for yr in sorted(ocf, reverse=True) if c in ocf[yr]), None)
        stocks[t] = build(y, q, r_now, r_prev, e_now, e_prev, n_now,
                          ocf[yr][c] if yr else None, yr, dbt, eq)
    save_json(OUT, {"updated": dt.date.today().isoformat(), "version": VERSION, "quarter": f"CY{qs[0][0]}Q{qs[0][1]}",
                    "source": "SEC EDGAR XBRL frames", "stocks": stocks})
    us_missing = [t for t in tickers if t in cik and t not in stocks]
    print(f"Fundamentals: {len(stocks)} of {len(tickers)} stocks ({len(fallback)} via company fallback); "
          f"{len(FAILED)} failed downloads")
    print("Still missing (SEC-registered, mostly foreign 20-F filers):", " ".join(us_missing))


if __name__ == "__main__":
    main()
