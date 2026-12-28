"""Rule C (fundamentals filter) for the practice options list.

A stock passes when all of these hold:
  1. Growth: latest reported quarter's revenue is above the same quarter a year
     earlier (SEC filings). Annual figures count only if that year ended within
     ~6 months; otherwise the stock is judged on the analyst checks only.
  2. No top-10 research firm (Analyst Ledger leaderboard) currently rates it
     Sell-type.
  3. No top-10 research firm downgraded it in the last 30 days.
Index funds (QQQ) are exempt. Output: docs/data/rule_c.json
"""
import datetime as dt
import os
import re
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyst_scores import norm_firm  # noqa: E402
from common import DATA, DOCS, load_json, save_json, stance  # noqa: E402
from ledger_signal import buffett, peg  # noqa: E402

TICKERS = ["NBIS", "COHR", "NVDA", "LLY", "JPM", "AMZN", "BMY", "GILD", "RTX", "CSCO", "NFLX",
           "CRM", "USB", "PG", "KO", "WMB", "QQQ", "TSM", "MRK", "CLS", "PLTR", "ALAB", "VST",
           "CTSH", "MET", "FAST", "ORLY", "ORCL", "FTNT", "APH", "TXN",
           "SPY", "IWM", "TSLA", "MU", "AAPL", "AMD", "GOOGL", "META", "MSFT", "UBER", "INTC"]
EXEMPT = {"QQQ", "SPY", "IWM"}
TOP_N, DAYS = 10, 30
UA = {"User-Agent": "Analyst Ledger research bot contact@analystledger.com"}
REV = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
       "RevenuesNetOfInterestExpense"]
QFRAME = re.compile(r"^CY(\d{4})Q([1-4])$")


ANNUAL_MAX_DAYS = 183   # annual data counts for Rule C only if its year ended within ~6 months


def annual_age_days(label):
    """'FY 2025' -> days since 31 Dec 2025; 'FY to 2025-10' -> days since end of Oct 2025."""
    m = re.search(r"(\d{4})-(\d{2})", label)
    if m:
        y, mo = int(m[1]), int(m[2])
        end = dt.date(y + (mo == 12), mo % 12 + 1, 1) - dt.timedelta(days=1)
    else:
        m = re.search(r"(\d{4})", label)
        if not m:
            return 10 ** 6
        end = dt.date(int(m[1]), 12, 31)
    return (dt.date.today() - end).days


def cik_map():
    r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=UA, timeout=30)
    r.raise_for_status()
    return {v["ticker"]: str(v["cik_str"]).zfill(10) for v in r.json().values()}


def sec_growth(cik):
    r = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", headers=UA, timeout=60)
    if r.status_code != 200:
        return None
    gaap = r.json().get("facts", {}).get("us-gaap", {})
    q = {}
    for c in REV:
        for u in gaap.get(c, {}).get("units", {}).get("USD", []):
            m = QFRAME.match(u.get("frame", ""))
            if m:
                q[(int(m[1]), int(m[2]))] = max(q.get((int(m[1]), int(m[2])), 0), u["val"])
    if not q:
        return None
    y, n = max(q)
    if (y - 1, n) not in q or (y, n) < (dt.date.today().year - 1, 1):
        return None
    now, before = q[(y, n)], q[(y - 1, n)]
    chg = (now / before - 1) * 100 if before else None
    return {"ok": now > before, "how": f"revenue Q{n} {y} {chg:+.1f}% vs a year earlier"}


def eps_beat(t):
    try:
        r = requests.get(f"https://api.nasdaq.com/api/company/{t}/earnings-surprise", timeout=20,
                         headers={"User-Agent": "Mozilla/5.0 (analystledger rule C)", "Accept": "application/json"})
        rows = (((r.json() or {}).get("data") or {}).get("earningsSurpriseTable") or {}).get("rows") or []
        x = rows[0]
        act, est = float(x["eps"]), float(x["consensusForecast"])
        return {"ok": act >= est, "how": f"latest EPS {act} vs consensus {est} ({x.get('dateReported', '')})"}
    except Exception:
        return None


def analyst_check(t, top):
    d = load_json(os.path.join(DOCS, "data", "hist", t.lower() + ".json"), {}) or {}
    cut = (dt.date.today() - dt.timedelta(days=DAYS)).isoformat()
    latest, downs = {}, []
    for date, firm, frm, to, action, *_ in sorted(d.get("a", []), key=lambda a: a[0]):
        f = norm_firm(firm)
        if f not in top:
            continue
        if to:
            latest[f] = (date, to)
        if date >= cut and (action == "downgrade" or (stance(frm) == "bullish" and stance(to) != "bullish" and to)):
            downs.append(f"{f} {frm or '?'}→{to} on {date}")
    sells = [f"{f} {r}" for f, (_, r) in latest.items() if stance(r) == "bearish"]
    buys = sum(1 for _, r in latest.values() if stance(r) == "bullish")
    return {"ok": not sells and not downs, "sells": sells, "downgrades": downs, "top_firm_buys": buys}


def main():
    rank = load_json(os.path.join(DOCS, "data", "firm_ranking.json"), {}) or {}
    top = [f["firm"] for f in rank.get("firms", [])[:TOP_N]]
    try:
        ciks = cik_map()
    except Exception as e:
        print("SEC ticker map failed:", e)
        ciks = {}
    out = {"updated": dt.date.today().isoformat(), "top_firms": top, "stocks": {}}
    for t in TICKERS:
        if t in EXEMPT:
            out["stocks"][t] = {"pass": True, "note": "index fund, exempt"}
            continue
        f = ((load_json(os.path.join(DATA, "fundamentals.json"), {}) or {}).get("stocks") or {}).get(t) or {}
        hist = load_json(os.path.join(DOCS, "data", "hist", t.lower() + ".json"), {}) or {}
        peg_info = peg(f, hist["p"][-1][1] if hist.get("p") else None)
        b = buffett(f, hist["p"][-1][1] if hist.get("p") else None, financial=t in {"JPM", "CB", "USB"})
        buffett_info = ({"result": b["result"], "pe": b["pe"],
                         "failed": [k for k, v in b["checks"].items() if v["ok"] is False]} if b else None)
        if f.get("period") == "annual" and annual_age_days(f.get("q", "")) > ANNUAL_MAX_DAYS:
            f = {}          # annual figures too old to judge growth now: analysts-only, as before
        g = ({"ok": f["rev_g"] > 0, "how": f"revenue {f['q']} {f['rev_g']:+.1f}% vs a year earlier"}
             if f.get("rev_g") is not None else None)
        if g is None and t in ciks:
            g = sec_growth(ciks[t])
        if g is None:
            g = eps_beat(t)
        a = analyst_check(t, top)
        res = {"growth": g, "analysts": a, "peg_info_only": peg_info, "buffett_info_only": buffett_info,
               "pass": bool(g and g["ok"]) and a["ok"] if g else a["ok"],
               "note": "" if g else "no growth data, judged on analysts only"}
        out["stocks"][t] = res
        print(t, "PASS" if res["pass"] else "FAIL", (g or {}).get("how", "no growth data"),
              "| sells:", a["sells"], "| downgrades:", a["downgrades"])
    save_json(os.path.join(DOCS, "data", "rule_c.json"), out)


if __name__ == "__main__":
    main()
