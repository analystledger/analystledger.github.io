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
VERSION = 7   # bump to force a refresh after a method change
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


IFRS = {
    "rev": ["Revenue", "RevenueFromContractsWithCustomers", "RevenueFromSaleOfGoods"],
    "ni": ["ProfitLossAttributableToOwnersOfParent", "ProfitLoss"],
    "eps": ["DilutedEarningsLossPerShare", "BasicEarningsLossPerShare"],
    "equity": ["EquityAttributableToOwnersOfParent", "Equity"],
    "debt": ["NoncurrentPortionOfNoncurrentBorrowings", "LongtermBorrowings", "NoncurrentFinancialLiabilities"],
    "ocf": ["CashFlowsFromUsedInOperatingActivities"],
}
GAAP = {
    "rev": REV, "ni": ["NetIncomeLoss", "ProfitLoss"], "eps": ["EarningsPerShareDiluted", "EarningsPerShareBasic"],
    "equity": EQUITY, "debt": DEBT, "ocf": ["NetCashProvidedByUsedInOperatingActivities"],
}


def _rows(tax, concepts, per_share=False):
    """Rows for the first concept that has data, in the concept's main unit (any currency)."""
    for c in concepts:
        units = tax.get(c, {}).get("units", {})
        keys = [u for u in units if ("/shares" in u) == per_share]
        if keys:
            u = max(keys, key=lambda k: len(units[k]))
            return units[u]
    return []


def annual_fallback(facts):
    """Latest full year vs the year before, from US-GAAP (10-K) or IFRS (20-F) facts."""
    for name, m in (("us-gaap", GAAP), ("ifrs-full", IFRS)):
        tax = facts.get(name, {})
        if not tax:
            continue

        def years(concepts, per_share=False):
            out = {}
            for r in _rows(tax, concepts, per_share):
                if "start" in r and 350 <= _days(r["start"], r["end"]) <= 380:
                    out.setdefault(r["end"], r["val"])
            return out

        rev = years(m["rev"])
        if name == "us-gaap" and not rev:
            nii, non = years(BANK[:1]), years(BANK[1:])
            rev = {k: nii[k] + non[k] for k in nii if k in non}
        if not rev:
            continue
        end = max(rev)
        if _days(end, dt.date.today().isoformat()) > 600:      # older than ~20 months: too stale
            continue
        prev = next((e for e in sorted(rev, reverse=True) if 340 <= _days(e, end) <= 390), None)
        eps, ni, ocf = years(m["eps"], True), years(m["ni"]), years(m["ocf"])
        eps_prev = eps.get(prev) if prev else None

        def inst(concepts):
            rows = [r for r in _rows(tax, concepts) if "start" not in r]
            return max(rows, key=lambda r: r["end"])["val"] if rows else None
        res = build(int(end[:4]), 0, rev[end], rev.get(prev) if prev else None, eps.get(end), eps_prev,
                    ni.get(end), ocf.get(end), int(end[:4]), inst(m["debt"]), inst(m["equity"]))
        res["q"] = f"FY {end[:4]}" if end[5:7] == "12" else f"FY to {end[:7]}"
        res["period"] = "annual"
        units = [u for c in m["ni"] for u in tax.get(c, {}).get("units", {})]
        e_now = eps.get(end)
        if name == "us-gaap" and units and units[0] == "USD" and e_now and ni.get(end):
            add_ttm(res, ni.get(end), ni.get(prev) if prev else None, ni[end] / e_now, "last full year")
        res["standard"] = "IFRS" if name == "ifrs-full" else "US GAAP"
        return res
    return None


def company_fallback(c, qs):
    """Read one company's full SEC facts and build the same fields as the frames path."""
    d = get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{c}.json")
    facts = (d or {}).get("facts", {})
    gaap = facts.get("us-gaap", {})
    if not gaap:
        return annual_fallback(facts)
    rev = company_quarters(gaap, REV)
    if not rev:
        nii, non = company_quarters(gaap, BANK[:1]), company_quarters(gaap, BANK[1:])
        rev = {k: nii[k] + non[k] for k in nii if k in non}
    latest = next(((y, q) for y, q in qs[:3] if (y, q) in rev), None)
    if not latest:
        return annual_fallback(facts)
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
    now_, prev_, sh_ = company_ttm(c)
    return add_ttm(build(y, q, rev.get((y, q)), rev.get((y - 1, q)), eps.get((y, q)), eps.get((y - 1, q)),
                 ni.get((y, q)), ocf, ocf_year, last_instant(DEBT), last_instant(EQUITY)), now_, prev_, sh_, "12 months")


def add_ttm(res, ni_now, ni_prev, shares, basis):
    """12-month net income now and a year earlier; EPS = net income / latest diluted share count
    (total income is not distorted by stock splits the way per-share history is)."""
    res["ni_ttm"], res["ni_ttm_prev"], res["shares"], res["eps_basis"] = ni_now, ni_prev, shares, basis
    ok = ni_now is not None and shares
    res["eps_ttm"] = round(ni_now / shares, 4) if ok else None
    res["eps_ttm_prev"] = round(ni_prev / shares, 4) if ok and ni_prev is not None else None
    res["eps_ttm_g"] = (round((ni_now / ni_prev - 1) * 100, 1)
                        if ni_now is not None and ni_prev and ni_prev > 0 else None)
    return res


def company_ttm(c):
    """12-month net income (now and a year earlier) and latest diluted shares from one company's
    own filings. Works for any financial year: a missing fiscal Q4 = full year minus 9-month YTD."""
    d = get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{c}.json")
    gaap = (d or {}).get("facts", {}).get("us-gaap", {})
    rows = []
    for cc in ("NetIncomeLoss", "ProfitLoss"):
        rows = gaap.get(cc, {}).get("units", {}).get("USD", [])
        if rows:
            break
    q3, ytd9, fy = {}, {}, {}
    for r in rows:
        if "start" not in r:
            continue
        n = _days(r["start"], r["end"])
        tgt = q3 if 75 <= n <= 105 else ytd9 if 255 <= n <= 285 else fy if 350 <= n <= 380 else None
        if tgt is not None:
            tgt.setdefault(r["end"], r["val"])
    for end, v in fy.items():                       # derive fiscal Q4 where only the year is reported
        if end not in q3:
            e9 = next((e for e in ytd9 if 75 <= _days(e, end) <= 105), None)
            if e9 is not None:
                q3[end] = v - ytd9[e9]
    ends = sorted(q3, reverse=True)

    def sum4(i):
        win = ends[i:i + 4]
        if len(win) < 4 or any(not 80 <= _days(b, a) <= 100 for a, b in zip(win, win[1:])):
            return None
        return float(sum(q3[e] for e in win))
    now = sum4(0) if ends else None
    prev = None
    if ends:
        j = next((k for k, e in enumerate(ends) if 350 <= _days(e, ends[0]) <= 380), None)
        prev = sum4(j) if j is not None else None
    sh = None
    for r in gaap.get("WeightedAverageNumberOfDilutedSharesOutstanding", {}).get("units", {}).get("shares", []):
        if "start" in r and 75 <= _days(r["start"], r["end"]) <= 105 and (sh is None or r["end"] > sh[0]):
            sh = (r["end"], r["val"])
    return now, prev, sh[1] if sh else None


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


def ttm(by_q, annual, y, q):
    """Sum of the 4 quarters ending (y, q). A missing Q4 is derived as full year minus Q1-Q3."""
    total = 0.0
    for _ in range(4):
        v = by_q.get((y, q))
        if v is None and q == 4 and annual.get(y) is not None:
            parts = [by_q.get((y, k)) for k in (1, 2, 3)]
            v = None if None in parts else annual[y] - sum(parts)
        if v is None:
            return None
        total += v
        q -= 1
        if q == 0:
            y, q = y - 1, 4
    return round(total, 4)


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

    qs_all = quarters(dt.date.today(), 12)
    qs = qs_all[:6]
    ni_q = {(y, q): frame("NetIncomeLoss", "USD", f"CY{y}Q{q}") for y, q in qs_all}
    ni_y = {yr: frame("NetIncomeLoss", "USD", f"CY{yr}")
            for yr in range(dt.date.today().year - 3, dt.date.today().year)}
    sh_q = {(y, q): frame("WeightedAverageNumberOfDilutedSharesOutstanding", "shares", f"CY{y}Q{q}")
            for y, q in qs_all[:3]}
    rev, eps, ni = {}, {}, {}
    for y, q in qs:
        p = f"CY{y}Q{q}"
        rev[(y, q)] = [frame(c, "USD", p) for c in REV]
        nii, non = frame(BANK[0], "USD", p), frame(BANK[1], "USD", p)
        rev[(y, q)].append({k: nii[k] + non[k] for k in nii if k in non})
        eps[(y, q)] = frame("EarningsPerShareDiluted", "USD-per-shares", p)
        ni[(y, q)] = ni_q[(y, q)]
    inst = [f"CY{y}Q{q}I" for y, q in qs[:3]]
    debt = [[frame(c, "USD", p) for c in DEBT] for p in inst]
    equity = [[frame(c, "USD", p) for c in EQUITY] for p in inst]
    ocf = {yr: frame("NetCashProvidedByUsedInOperatingActivities", "USD", f"CY{yr}")
           for yr in (dt.date.today().year - 1, dt.date.today().year - 2)}

    stocks, fallback, ttm_fb = {}, [], []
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
        bq = {k: v.get(c) for k, v in ni_q.items() if c in v}
        by = {k: v.get(c) for k, v in ni_y.items() if c in v}
        now, prev = ttm(bq, by, y, q), ttm(bq, by, y - 1, q)
        sh = (sh_q.get((y, q)) or {}).get(c)
        if now is None or prev is None or not sh:
            now, prev, sh = company_ttm(c)
            ttm_fb.append(t)
        add_ttm(stocks[t], now, prev, sh, "12 months")
    save_json(OUT, {"updated": dt.date.today().isoformat(), "version": VERSION, "quarter": f"CY{qs[0][0]}Q{qs[0][1]}",
                    "source": "SEC EDGAR XBRL frames", "stocks": stocks})
    us_missing = [t for t in tickers if t in cik and t not in stocks]
    print(f"Fundamentals: {len(stocks)} of {len(tickers)} stocks ({len(fallback)} via company fallback); "
          f"{len(FAILED)} failed downloads; 12-month earnings from company filings for {len(ttm_fb)}; "
          f"PEG inputs for {sum(1 for v in stocks.values() if v.get('eps_ttm') is not None)}")
    print("Still missing (SEC-registered, mostly foreign 20-F filers):", " ".join(us_missing))


if __name__ == "__main__":
    main()
