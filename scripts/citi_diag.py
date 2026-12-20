import re, requests
UA = {"User-Agent": "Analyst Ledger research bot contact@analystledger.com"}
m = requests.get("https://www.sec.gov/files/company_tickers.json", headers=UA, timeout=30).json()
cik = {v["ticker"]: str(v["cik_str"]).zfill(10) for v in m.values()}
print("CIK C", cik.get("C"))
d = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik['C']}.json", headers=UA, timeout=90)
print("status", d.status_code)
j = d.json()
print("entity", j.get("entityName"), "taxonomies", list(j.get("facts", {})))
for tax, cs in j.get("facts", {}).items():
    print("TAX", tax, len(cs))
    for c, v in cs.items():
        if re.search(r"Revenue|Interest|Income|EarningsPerShare|NetIncome|Equity|Debt|OperatingActivities", c):
            for u, rows in v.get("units", {}).items():
                recent = [r for r in rows if r.get("end", "") >= "2025-06-01"]
                if recent:
                    last = max(recent, key=lambda r: (r["end"], r.get("filed", "")))
                    q = [r for r in recent if "start" in r]
                    print("C", tax, c, u, "n_recent", len(recent), "last", last.get("start"), last["end"], last.get("form"), last.get("fp"), last.get("frame"), last["val"], "dur_facts", len(q))
