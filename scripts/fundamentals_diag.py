"""One-off diagnostic: why do some US filers have no fundamentals?"""
import json, os, re, sys, collections
import requests
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, DOCS
UA = {"User-Agent": "Analyst Ledger research bot contact@analystledger.com"}
m = requests.get("https://www.sec.gov/files/company_tickers.json", headers=UA, timeout=30).json()
cik = {v["ticker"].replace("-", ".").upper(): str(v["cik_str"]).zfill(10) for v in m.values()}
have = json.load(open(os.path.join(DATA, "fundamentals.json")))["stocks"]
tick = sorted(f[:-5].upper() for f in os.listdir(os.path.join(DOCS, "data", "hist")) if f.endswith(".json") and f != "consensus.json")
missing_us = [t for t in tick if t in cik and t not in have]
no_cik = [t for t in tick if t not in cik]
print("MISSING_US", len(missing_us), " ".join(missing_us))
print("NO_CIK", len(no_cik), " ".join(no_cik))
Q = re.compile(r"^CY\d{4}Q[1-4]$")
cnt = collections.Counter()
for t in missing_us:
    d = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik[t]}.json", headers=UA, timeout=60)
    if d.status_code != 200:
        print("DIAG", t, "status", d.status_code); continue
    facts = d.json().get("facts", {})
    best = []
    for tax, concepts in facts.items():
        for c, v in concepts.items():
            if not re.search(r"Revenue|Sales|InterestAndDividendIncome|NoninterestIncome", c):
                continue
            for unit, rows in v.get("units", {}).items():
                fr = sorted({r["frame"] for r in rows if Q.match(r.get("frame", ""))})
                if fr:
                    best.append((fr[-1], len(fr), f"{tax}:{c}"))
    best.sort(reverse=True)
    top = [b for b in best if b[0] >= "CY2026Q1"][:4]
    for b in top: cnt[b[2]] += 1
    print("DIAG", t, "|", "; ".join(f"{c} last={f} n={n}" for f, n, c in top) or "no quarterly revenue-like frames")
print("CONCEPTS", cnt.most_common(15))
